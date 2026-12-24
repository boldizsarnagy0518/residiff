//! Matching old and new rows by key, one part at a time.
//!
//! The comparison walks over the same parts up to three times (count, test rules, collect examples).
//! Each walk is a [`Pass`]: it receives the rows and keeps whatever it needs.

use std::collections::HashMap;
use std::path::Path;
use std::sync::Mutex;
use std::sync::atomic::{AtomicUsize, Ordering};

use xxhash_rust::xxh3::xxh3_128;

use crate::error::Result;
use crate::input::Detected;
use crate::partition::{Part, Partitions, RowReader, decode, encode, skip};
use crate::value::{ColumnType, DecimalComma, Value, convert, convert_decimal_comma};

/// Receives every key of both tables exactly once.
pub trait Pass: Send {
    fn only_in_old(&mut self, _key: &[u8]) {}
    fn only_in_new(&mut self, _key: &[u8]) {}
    /// A key with more than one row on at least one side. `differs` is false if both sides hold the
    /// same rows, in any order.
    fn repeated(&mut self, _key: &[u8], _old_rows: u64, _new_rows: u64, _differs: bool) {}
    /// A key with exactly one row on each side. If `identical` is true, every cell is equal and
    /// `new` holds the same values as `old`. Columns that were not asked for are missing values.
    fn matched(&mut self, key: &[u8], old: &[Value], new: &[Value], identical: bool);
}

/// Runs one pass over all parts, several parts at a time. `make` creates an empty pass for each
/// part; the caller merges the results. `wanted` says which columns the pass needs.
pub fn run<P: Pass>(
    partitions: &Partitions,
    threads: usize,
    wanted: &[bool],
    make: impl Fn() -> P + Sync,
) -> Result<Vec<P>> {
    let cells = CellTypes::new(partitions);
    let next = AtomicUsize::new(0);
    let results = Mutex::new(Vec::new());
    // Every worker takes the next part until none is left. The Mutex is locked only to store a result.
    let worker = || -> Result<()> {
        while let Some(part) = partitions.parts.get(next.fetch_add(1, Ordering::Relaxed)) {
            let mut pass = make();
            join_part(part, &cells, wanted, &mut pass)?;
            match results.lock() {
                Ok(mut results) => results.push(pass),
                Err(poisoned) => poisoned.into_inner().push(pass),
            }
        }
        Ok(())
    };
    let workers = threads.clamp(1, partitions.parts.len().max(1));
    std::thread::scope(|scope| {
        let handles: Vec<_> = (0..workers).map(|_| scope.spawn(worker)).collect();
        for handle in handles {
            handle
                .join()
                .unwrap_or_else(|panic| std::panic::resume_unwind(panic))?;
        }
        Ok(())
    })
    .map(|()| match results.into_inner() {
        Ok(results) => results,
        Err(poisoned) => poisoned.into_inner(),
    })
}

/// How to read the cells of a column: the common type, and if the text in this file has decimal commas.
type CellType = (ColumnType, bool);

struct CellTypes {
    old: Vec<CellType>,
    new: Vec<CellType>,
}

impl CellTypes {
    fn new(partitions: &Partitions) -> Self {
        let one_file = |found: &[Detected]| -> Vec<CellType> {
            let commas = found.iter().map(|d| d.decimal_comma == DecimalComma::Yes);
            partitions.types.iter().copied().zip(commas).collect()
        };
        CellTypes {
            old: one_file(&partitions.old_found),
            new: one_file(&partitions.new_found),
        }
    }
}

/// One side of a part in memory: the first row of every key, and a summary of repeated keys.
struct Side {
    bytes: Vec<u8>,
    /// Maps the 128-bit hash of a key to its row. Using the hash instead of the key itself keeps the map
    /// small and avoids borrowing from `bytes`. Two different keys with the same hash are not a
    /// practical concern: for a billion rows the chance is below 1 in 10^20.
    rows: HashMap<u128, Slot>,
}

struct Slot {
    start: usize,
    key_len: usize,
    cells_len: usize,
    count: u64,
    /// Sum of the hashes of all rows with this key, calculated only for repeated keys. A sum does
    /// not depend on the order of the rows.
    fingerprint: u128,
}

impl Side {
    fn load(path: &Path, types: &[CellType]) -> Result<Side> {
        let mut side = Side {
            bytes: Vec::new(),
            rows: HashMap::new(),
        };
        let mut reader = RowReader::open(path)?;
        while let Some((key, cells)) = reader.next_row()? {
            let hash = xxh3_128(key);
            if let Some(slot) = side.rows.get_mut(&hash) {
                if slot.count == 1 {
                    let start = slot.start + slot.key_len;
                    let first = &side.bytes[start..start + slot.cells_len];
                    slot.fingerprint = row_fingerprint(first, types);
                }
                slot.count += 1;
                slot.fingerprint = slot.fingerprint.wrapping_add(row_fingerprint(cells, types));
                continue;
            }
            let slot = Slot {
                start: side.bytes.len(),
                key_len: key.len(),
                cells_len: cells.len(),
                count: 1,
                fingerprint: 0,
            };
            side.bytes.extend_from_slice(key);
            side.bytes.extend_from_slice(cells);
            side.rows.insert(hash, slot);
        }
        Ok(side)
    }

    fn key(&self, slot: &Slot) -> &[u8] {
        &self.bytes[slot.start..slot.start + slot.key_len]
    }

    fn cells(&self, slot: &Slot) -> &[u8] {
        let start = slot.start + slot.key_len;
        &self.bytes[start..start + slot.cells_len]
    }
}

/// Hash of the typed values, so that `1.50` in a CSV file and `1.5` in a Parquet file agree.
fn row_fingerprint(mut cells: &[u8], types: &[CellType]) -> u128 {
    let mut typed = Vec::with_capacity(cells.len());
    for cell_type in types {
        encode(&typed_cell(&mut cells, *cell_type), &mut typed);
    }
    xxh3_128(&typed)
}

fn typed_cell(cells: &mut &[u8], (column_type, decimal_comma): CellType) -> Value {
    let value = decode(cells);
    if decimal_comma {
        convert_decimal_comma(value, column_type)
    } else {
        convert(value, column_type)
    }
}

fn decode_cells(mut cells: &[u8], types: &[CellType], wanted: &[bool], row: &mut [Value]) {
    for ((slot, cell_type), wanted) in row.iter_mut().zip(types).zip(wanted) {
        if *wanted {
            *slot = typed_cell(&mut cells, *cell_type);
        } else {
            skip(&mut cells);
        }
    }
}

fn join_part(part: &Part, types: &CellTypes, wanted: &[bool], pass: &mut impl Pass) -> Result<()> {
    let old = Side::load(&part.old, &types.old)?;
    let new = Side::load(&part.new, &types.new)?;
    // Two row buffers for the whole part, instead of new ones for every row.
    let mut old_row = vec![Value::Null; wanted.len()];
    let mut new_row = vec![Value::Null; wanted.len()];

    for (hash, old_slot) in &old.rows {
        let key = old.key(old_slot);
        let new_slot = new.rows.get(hash);
        let new_count = new_slot.map_or(0, |s| s.count);
        if old_slot.count > 1 || new_count > 1 {
            let differs = match new_slot {
                Some(s) => s.count != old_slot.count || s.fingerprint != old_slot.fingerprint,
                None => true,
            };
            pass.repeated(key, old_slot.count, new_count, differs);
            continue;
        }
        let Some(new_slot) = new_slot else {
            pass.only_in_old(key);
            continue;
        };
        let old_cells = old.cells(old_slot);
        let new_cells = new.cells(new_slot);
        decode_cells(old_cells, &types.old, wanted, &mut old_row);
        // Equal bytes mean equal values, which is the common case and saves decoding the row twice. That
        // holds with decimal commas too: `2,50` would make a column without them a text column.
        if old_cells == new_cells {
            pass.matched(key, &old_row, &old_row, true);
        } else {
            decode_cells(new_cells, &types.new, wanted, &mut new_row);
            pass.matched(key, &old_row, &new_row, false);
        }
    }
    for (hash, new_slot) in &new.rows {
        if old.rows.contains_key(hash) {
            continue;
        }
        if new_slot.count > 1 {
            pass.repeated(new.key(new_slot), 0, new_slot.count, true);
        } else {
            pass.only_in_new(new.key(new_slot));
        }
    }
    Ok(())
}
