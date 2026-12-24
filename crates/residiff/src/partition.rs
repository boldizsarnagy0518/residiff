//! Splitting two tables into small parts on disk.
//!
//! Both files are read once. Every row goes into one of many temporary files, chosen by a hash of its
//! key. Rows with the same key therefore always meet in the same part, and each part is small
//! enough to be loaded into memory. This is what makes files larger than memory possible.

use std::fs::File;
use std::io::{BufReader, BufWriter, ErrorKind, Read, Write};
use std::path::{Path, PathBuf};

use tempfile::TempDir;
use xxhash_rust::xxh3::xxh3_64_with_seed;

use crate::error::Result;
use crate::input::{Detected, Table};
use crate::value::{ColumnType, Decimal, Value, canonical_key};

const MAX_PARTS: u64 = 128;
/// Small parts keep all processor cores busy and stay well below the memory limit.
const TARGET_PART_BYTES: u64 = 8 << 20;
/// How many files an oversized part is split into, and how often that is repeated.
const SPLIT_INTO: usize = 8;
const MAX_SPLIT_DEPTH: u64 = 4;

/// One part of both tables, as two temporary files.
pub struct Part {
    pub old: PathBuf,
    pub new: PathBuf,
}

/// Both tables, split into parts. The temporary folder is deleted when this value is dropped.
pub struct Partitions {
    pub parts: Vec<Part>,
    /// The common type of each compared column.
    pub types: Vec<ColumnType>,
    /// Type and decimal commas of each compared column in the old and in the new file.
    pub old_found: Vec<Detected>,
    pub new_found: Vec<Detected>,
    // Never read, but it has to live as long as the parts: dropping it deletes the files.
    _folder: TempDir,
}

/// Which columns to read from one table: first the keys, then the compared columns.
pub struct Selection<'a> {
    pub table: &'a Table,
    pub keys: Vec<usize>,
    pub compared: Vec<usize>,
}

/// Reads both files and splits them. `part_limit` is the size in bytes that one part may have.
pub fn partition(old: &Selection, new: &Selection, part_limit: u64) -> Result<Partitions> {
    let folder = TempDir::with_prefix("residiff-")?;
    let bytes = old.table.estimated_bytes() + new.table.estimated_bytes();
    let count = (bytes / TARGET_PART_BYTES + 1).min(MAX_PARTS) as usize;

    // The two files are independent, so they are read at the same time. A scoped thread may borrow
    // `folder` and the selections, because the scope ends before they do.
    let (old_result, new_result) = std::thread::scope(|scope| {
        let old_reader = scope.spawn(|| split_table(old, folder.path(), "old", count));
        let new_result = split_table(new, folder.path(), "new", count);
        (old_reader.join(), new_result)
    });
    let old_found = old_result.unwrap_or_else(|panic| std::panic::resume_unwind(panic))?;
    let new_found = new_result?;

    let mut parts = Vec::new();
    for i in 0..count {
        let part = Part {
            old: part_path(folder.path(), "old", i),
            new: part_path(folder.path(), "new", i),
        };
        split_if_too_large(part, part_limit, 1, &mut parts)?;
    }
    let types = old_found
        .iter()
        .zip(&new_found)
        .map(|(a, b)| a.column_type.combine(b.column_type))
        .collect();
    Ok(Partitions {
        parts,
        types,
        old_found,
        new_found,
        _folder: folder,
    })
}

fn part_path(folder: &Path, side: &str, i: usize) -> PathBuf {
    folder.join(format!("{side}-{i}"))
}

/// Writes one table into its part files and returns what was found out about the compared columns.
fn split_table(
    selection: &Selection,
    folder: &Path,
    side: &str,
    count: usize,
) -> Result<Vec<Detected>> {
    let mut writers = Vec::with_capacity(count);
    for i in 0..count {
        writers.push(BufWriter::with_capacity(
            1 << 16,
            File::create(part_path(folder, side, i))?,
        ));
    }
    let key_count = selection.keys.len();
    let wanted: Vec<usize> = selection
        .keys
        .iter()
        .chain(&selection.compared)
        .copied()
        .collect();

    let mut key = Vec::new();
    let mut cells = Vec::new();
    let found = selection.table.read_rows(&wanted, |row| {
        key.clear();
        cells.clear();
        let (key_cells, compared) = row.split_at_mut(key_count);
        for cell in key_cells {
            // Moves the value out of the row; the reader fills the slot again for the next row.
            encode(
                &canonical_key(std::mem::replace(cell, Value::Null)),
                &mut key,
            );
        }
        for cell in compared {
            encode(cell, &mut cells);
        }
        let part = part_of(&key, count, 0);
        write_row(&mut writers[part], &key, &cells)?;
        Ok(())
    })?;
    for mut writer in writers {
        writer.flush()?;
    }
    Ok(found[key_count..].to_vec())
}

fn part_of(key: &[u8], count: usize, depth: u64) -> usize {
    // A different seed at each depth, otherwise splitting a part again would put
    // all its rows into the same new part.
    (xxh3_64_with_seed(key, depth) % count as u64) as usize
}

/// Keeps a part if it is small enough, otherwise splits it again.
///
/// A part that is large only because one key repeats very often cannot be split. That is harmless:
/// the join keeps one row per key in memory, so repeated keys cost disk space but no memory.
fn split_if_too_large(part: Part, limit: u64, depth: u64, done: &mut Vec<Part>) -> Result<()> {
    let size = std::fs::metadata(&part.old)?.len() + std::fs::metadata(&part.new)?.len();
    if size <= limit || depth > MAX_SPLIT_DEPTH {
        done.push(part);
        return Ok(());
    }
    for path in [&part.old, &part.new] {
        let mut writers = Vec::new();
        for i in 0..SPLIT_INTO {
            writers.push(BufWriter::new(File::create(child_path(path, i))?));
        }
        let mut reader = RowReader::open(path)?;
        while let Some((key, cells)) = reader.next_row()? {
            write_row(&mut writers[part_of(key, SPLIT_INTO, depth)], key, cells)?;
        }
        for mut writer in writers {
            writer.flush()?;
        }
        std::fs::remove_file(path)?;
    }
    for i in 0..SPLIT_INTO {
        let child = Part {
            old: child_path(&part.old, i),
            new: child_path(&part.new, i),
        };
        split_if_too_large(child, limit, depth + 1, done)?;
    }
    Ok(())
}

fn child_path(parent: &Path, i: usize) -> PathBuf {
    // "old-3" becomes "old-3.0", "old-3.1" and so on. The part number has no dot of its own.
    let name = parent.file_name().unwrap_or_default().to_string_lossy();
    parent.with_file_name(format!("{name}.{i}"))
}

// --- The row format: key length, cells length, key bytes, cell bytes ---

fn write_row(writer: &mut impl Write, key: &[u8], cells: &[u8]) -> Result<()> {
    writer.write_all(&(key.len() as u32).to_le_bytes())?;
    writer.write_all(&(cells.len() as u32).to_le_bytes())?;
    writer.write_all(key)?;
    writer.write_all(cells)?;
    Ok(())
}

pub struct RowReader {
    reader: BufReader<File>,
    buffer: Vec<u8>,
}

impl RowReader {
    pub fn open(path: &Path) -> Result<Self> {
        Ok(RowReader {
            reader: BufReader::with_capacity(1 << 18, File::open(path)?),
            buffer: Vec::new(),
        })
    }

    /// The next key and cells, or `None` at the end of the file.
    ///
    /// The two slices borrow from the reader's own buffer. The compiler therefore allows only one
    /// row at a time, which is exactly what a reused buffer needs.
    pub fn next_row(&mut self) -> Result<Option<(&[u8], &[u8])>> {
        let mut lengths = [0u8; 8];
        match self.reader.read_exact(&mut lengths) {
            Ok(()) => {}
            Err(e) if e.kind() == ErrorKind::UnexpectedEof => return Ok(None),
            Err(e) => return Err(e.into()),
        }
        let [a, b, c, d, e, f, g, h] = lengths;
        let key_len = u32::from_le_bytes([a, b, c, d]) as usize;
        let cells_len = u32::from_le_bytes([e, f, g, h]) as usize;
        self.buffer.resize(key_len + cells_len, 0);
        self.reader.read_exact(&mut self.buffer)?;
        Ok(Some(self.buffer.split_at(key_len)))
    }
}

// --- The cell format: one byte for the kind, then the content ---

pub fn encode(value: &Value, out: &mut Vec<u8>) {
    match value {
        Value::Null => out.push(0),
        Value::Bool(b) => out.extend([1, u8::from(*b)]),
        Value::Int(i) => {
            out.push(2);
            out.extend(i.to_le_bytes());
        }
        Value::Decimal(d) => {
            out.push(3);
            out.extend(d.digits.to_le_bytes());
            out.extend(d.scale.to_le_bytes());
        }
        Value::Float(f) => {
            out.push(4);
            out.extend(f.to_le_bytes());
        }
        Value::Date(d) => {
            out.push(5);
            out.extend(d.to_le_bytes());
        }
        Value::Timestamp(t) => {
            out.push(6);
            out.extend(t.to_le_bytes());
        }
        Value::Text(text) => {
            out.push(7);
            out.extend((text.len() as u32).to_le_bytes());
            out.extend(text.as_bytes());
        }
    }
}

/// Reads one value and moves `bytes` forward to the next one.
///
/// The bytes were written by [`encode`] in the same run, so a wrong length is a bug in this file. In that
/// case the slicing below panics, which is better than returning wrong data.
pub fn decode(bytes: &mut &[u8]) -> Value {
    match take::<1>(bytes) {
        [0] => Value::Null,
        [1] => Value::Bool(take::<1>(bytes) == [1]),
        [2] => Value::Int(i64::from_le_bytes(take(bytes))),
        [3] => Value::Decimal(Decimal {
            digits: i128::from_le_bytes(take(bytes)),
            scale: u32::from_le_bytes(take(bytes)),
        }),
        [4] => Value::Float(f64::from_le_bytes(take(bytes))),
        [5] => Value::Date(i32::from_le_bytes(take(bytes))),
        [6] => Value::Timestamp(i64::from_le_bytes(take(bytes))),
        _ => {
            let len = u32::from_le_bytes(take(bytes)) as usize;
            let (text, rest) = bytes.split_at(len);
            *bytes = rest;
            Value::Text(String::from_utf8_lossy(text).into_owned())
        }
    }
}

/// Moves past one value without creating it.
pub fn skip(bytes: &mut &[u8]) {
    let len = match take::<1>(bytes) {
        [0] => 0,
        [1] => 1,
        [2 | 4 | 6] => 8,
        [3] => 20,
        [5] => 4,
        _ => u32::from_le_bytes(take(bytes)) as usize,
    };
    *bytes = &bytes[len..];
}

fn take<const N: usize>(bytes: &mut &[u8]) -> [u8; N] {
    let (first, rest) = bytes.split_at(N);
    *bytes = rest;
    let mut array = [0; N];
    array.copy_from_slice(first);
    array
}

pub fn decode_key(mut bytes: &[u8]) -> Vec<Value> {
    let mut key = Vec::new();
    while !bytes.is_empty() {
        key.push(decode(&mut bytes));
    }
    key
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn values_survive_encoding() {
        let values = vec![
            Value::Null,
            Value::Bool(true),
            Value::Int(-7),
            Value::Decimal(Decimal::new(-1234, 2)),
            Value::Float(0.1),
            Value::Date(20_000),
            Value::Timestamp(-1),
            Value::Text("árvíztűrő".into()),
            Value::Text(String::new()),
        ];
        let mut bytes = Vec::new();
        for value in &values {
            encode(value, &mut bytes);
        }
        assert_eq!(decode_key(&bytes), values);

        let mut rest = bytes.as_slice();
        for _ in &values {
            skip(&mut rest);
        }
        assert!(rest.is_empty());
    }
}
