//! Reading CSV and Parquet files, one row at a time.

use std::fs::File;
use std::path::Path;

use arrow::array::{Array, ArrayRef, AsArray};
use arrow::compute::cast;
use arrow::datatypes::{
    DataType, Date32Type, Decimal128Type, Float64Type, Int64Type, TimeUnit,
    TimestampMicrosecondType,
};
use parquet::arrow::ProjectionMask;
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;

use crate::error::{Error, Result};
use crate::value::{ColumnType, Decimal, Value, is_missing_word, type_of_text};

/// A column as the file describes it, before any row is read.
#[derive(Debug, Clone)]
pub struct Column {
    pub name: String,
    /// `None` for CSV, where the type is known only after reading, and for Parquet types
    /// this tool cannot compare, such as lists.
    pub column_type: Option<ColumnType>,
    /// The type name to show to the user.
    pub type_name: String,
    pub supported: bool,
}

/// An input file whose columns are known.
pub struct Table {
    /// The path as the user gave it, for messages.
    pub path: String,
    format: Format,
    pub columns: Vec<Column>,
}

#[derive(Clone, Copy)]
enum Format {
    Csv { delimiter: u8 },
    Parquet,
}

impl Table {
    /// Opens a file and reads only its column names and types.
    pub fn open(path: &Path) -> Result<Table> {
        let shown = path.display().to_string();
        let extension = path
            .extension()
            .map(|e| e.to_string_lossy().to_lowercase())
            .unwrap_or_default();
        let format = match extension.as_str() {
            "csv" => Format::Csv { delimiter: b',' },
            "tsv" => Format::Csv { delimiter: b'\t' },
            "parquet" | "pq" => Format::Parquet,
            _ => return Err(Error::UnknownFileType { path: shown }),
        };
        let mut table = Table {
            path: shown,
            format,
            columns: Vec::new(),
        };
        table.columns = match format {
            Format::Csv { delimiter } => table.csv_columns(delimiter)?,
            Format::Parquet => table.parquet_columns()?,
        };
        for (i, column) in table.columns.iter().enumerate() {
            if table.columns[..i].iter().any(|c| c.name == column.name) {
                return Err(Error::RepeatedColumn {
                    path: table.path,
                    column: column.name.clone(),
                });
            }
        }
        Ok(table)
    }

    pub fn position(&self, name: &str) -> Option<usize> {
        self.columns.iter().position(|c| c.name == name)
    }

    /// Size on disk, for choosing how finely to split the data.
    pub fn estimated_bytes(&self) -> u64 {
        let size = std::fs::metadata(&self.path).map_or(0, |m| m.len());
        match self.format {
            Format::Csv { .. } => size,
            // Parquet is compressed. A rough guess is enough: parts that turn out too large
            // are split again later.
            Format::Parquet => size.saturating_mul(6),
        }
    }

    /// Reads the wanted columns row by row and hands each row to `on_row`, in the order of `wanted`.
    /// Returns the type of each wanted column.
    ///
    /// The row is a slice that is reused for the next row, so `on_row` has to copy
    /// what it wants to keep. That avoids allocating a new list for every row.
    pub fn read_rows(
        &self,
        wanted: &[usize],
        mut on_row: impl FnMut(&mut [Value]) -> Result<()>,
    ) -> Result<Vec<ColumnType>> {
        match self.format {
            Format::Csv { delimiter } => self.read_csv(delimiter, wanted, &mut on_row),
            Format::Parquet => self.read_parquet(wanted, &mut on_row),
        }
    }

    fn open_file(&self) -> Result<File> {
        File::open(&self.path).map_err(|source| Error::Open {
            path: self.path.clone(),
            source,
        })
    }

    fn read_error(&self, error: impl std::fmt::Display) -> Error {
        Error::Read {
            path: self.path.clone(),
            message: error.to_string(),
        }
    }

    // --- CSV ---

    fn csv_reader(&self, delimiter: u8) -> Result<csv::Reader<File>> {
        Ok(csv::ReaderBuilder::new()
            .delimiter(delimiter)
            .buffer_capacity(1 << 18)
            .from_reader(self.open_file()?))
    }

    fn csv_columns(&self, delimiter: u8) -> Result<Vec<Column>> {
        let mut reader = self.csv_reader(delimiter)?;
        let header = reader.headers().map_err(|e| self.read_error(e))?;
        Ok(header
            .iter()
            .map(|name| Column {
                name: name.to_string(),
                column_type: None,
                type_name: String::new(),
                supported: true,
            })
            .collect())
    }

    fn read_csv(
        &self,
        delimiter: u8,
        wanted: &[usize],
        on_row: &mut dyn FnMut(&mut [Value]) -> Result<()>,
    ) -> Result<Vec<ColumnType>> {
        let mut reader = self.csv_reader(delimiter)?;
        let mut types = vec![ColumnType::Empty; wanted.len()];
        let mut has_words = vec![false; wanted.len()];
        let mut row = vec![Value::Null; wanted.len()];
        let mut record = csv::StringRecord::new();
        while reader
            .read_record(&mut record)
            .map_err(|e| self.read_error(e))?
        {
            for (slot, &column) in wanted.iter().enumerate() {
                let text = &record[column];
                // CSV has no way to tell an empty text from a missing value.
                if text.is_empty() {
                    row[slot] = Value::Null;
                    continue;
                }
                // Once a column has turned out to be text, nothing can change that.
                if types[slot] != ColumnType::Text {
                    if is_missing_word(text) {
                        has_words[slot] = true;
                    } else {
                        types[slot] = types[slot].combine(type_of_text(text));
                    }
                }
                row[slot] = Value::Text(text.to_string());
            }
            on_row(&mut row)?;
        }
        // A column with nothing but words like `N/A` is a text column.
        for (column_type, has_words) in types.iter_mut().zip(has_words) {
            if *column_type == ColumnType::Empty && has_words {
                *column_type = ColumnType::Text;
            }
        }
        Ok(types)
    }

    // --- Parquet ---

    fn parquet_builder(&self) -> Result<ParquetRecordBatchReaderBuilder<File>> {
        ParquetRecordBatchReaderBuilder::try_new(self.open_file()?).map_err(|e| self.read_error(e))
    }

    fn parquet_columns(&self) -> Result<Vec<Column>> {
        let builder = self.parquet_builder()?;
        Ok(builder
            .schema()
            .fields()
            .iter()
            .map(|field| {
                let column_type = simple_type(field.data_type()).map(|(_, t)| t);
                Column {
                    name: field.name().clone(),
                    column_type,
                    type_name: type_name(field.data_type(), column_type),
                    supported: column_type.is_some(),
                }
            })
            .collect())
    }

    fn read_parquet(
        &self,
        wanted: &[usize],
        on_row: &mut dyn FnMut(&mut [Value]) -> Result<()>,
    ) -> Result<Vec<ColumnType>> {
        let builder = self.parquet_builder()?;
        let mask = ProjectionMask::roots(builder.parquet_schema(), wanted.iter().copied());
        let reader = builder
            .with_projection(mask)
            .with_batch_size(8192)
            .build()
            .map_err(|e| self.read_error(e))?;

        let mut row = vec![Value::Null; wanted.len()];
        for batch in reader {
            let batch = batch.map_err(|e| self.read_error(e))?;
            let mut columns = Vec::with_capacity(wanted.len());
            for &column in wanted {
                let name = &self.columns[column].name;
                // Looked up by name, because the reader returns columns in file order.
                let array = batch
                    .column_by_name(name)
                    .ok_or_else(|| self.read_error(format!("column {name} disappeared")))?;
                columns.push(to_values(array).map_err(|e| self.read_error(e))?);
            }
            for i in 0..batch.num_rows() {
                for (slot, column) in columns.iter_mut().enumerate() {
                    // `take` moves the value out and leaves Null behind, so texts are not copied.
                    row[slot] = std::mem::replace(&mut column[i], Value::Null);
                }
                on_row(&mut row)?;
            }
        }
        Ok(wanted
            .iter()
            .map(|&c| self.columns[c].column_type.unwrap_or(ColumnType::Text))
            .collect())
    }
}

/// Maps the many Arrow types to the few this tool works with. The first part is the Arrow type
/// to cast to, so that [`to_values`] has to handle only one array type per [`ColumnType`].
fn simple_type(data_type: &DataType) -> Option<(DataType, ColumnType)> {
    use DataType as D;
    let simple = match data_type {
        D::Boolean => (D::Boolean, ColumnType::Bool),
        D::Int8 | D::Int16 | D::Int32 | D::Int64 | D::UInt8 | D::UInt16 | D::UInt32 => {
            (D::Int64, ColumnType::Int)
        }
        // The largest unsigned numbers do not fit into Int64.
        D::UInt64 => (D::Decimal128(20, 0), ColumnType::Decimal),
        D::Float16 | D::Float32 | D::Float64 => (D::Float64, ColumnType::Float),
        D::Decimal128(p, s) if *s >= 0 => (D::Decimal128(*p, *s), ColumnType::Decimal),
        D::Date32 | D::Date64 => (D::Date32, ColumnType::Date),
        D::Timestamp(_, _) => (
            D::Timestamp(TimeUnit::Microsecond, None),
            ColumnType::Timestamp,
        ),
        D::Utf8 | D::LargeUtf8 | D::Utf8View => (D::Utf8, ColumnType::Text),
        D::Dictionary(_, values) => return simple_type(values),
        D::Null => (D::Null, ColumnType::Empty),
        _ => return None,
    };
    Some(simple)
}

/// Shows the size of floating point types, because losing it is a common cause of changes.
fn type_name(data_type: &DataType, column_type: Option<ColumnType>) -> String {
    match (data_type, column_type) {
        (DataType::Float32, _) => "float32".to_string(),
        (DataType::Float64, _) => "float64".to_string(),
        (_, Some(t)) => t.name().to_string(),
        (other, None) => other.to_string().to_lowercase(),
    }
}

fn to_values(array: &ArrayRef) -> std::result::Result<Vec<Value>, String> {
    let (arrow_type, column_type) = simple_type(array.data_type())
        .ok_or_else(|| format!("type {} is not supported", array.data_type()))?;
    if column_type == ColumnType::Empty {
        return Ok(vec![Value::Null; array.len()]);
    }
    // Timestamps with a time zone are stored in UTC. Casting them to "no time zone" directly would
    // convert them to local time, so the zone is replaced by UTC first.
    let array = match array.data_type() {
        DataType::Timestamp(unit, Some(_)) => {
            let utc = DataType::Timestamp(*unit, Some("UTC".into()));
            cast(array, &utc).map_err(|e| e.to_string())?
        }
        _ => array.clone(),
    };
    let array = cast(&array, &arrow_type).map_err(|e| e.to_string())?;

    // Every branch does the same thing: read cell `i` and wrap it in the matching Value.
    let cell: Box<dyn Fn(usize) -> Value + '_> = match column_type {
        ColumnType::Bool => {
            let cells = array.as_boolean();
            Box::new(|i| Value::Bool(cells.value(i)))
        }
        ColumnType::Int => {
            let cells = array.as_primitive::<Int64Type>();
            Box::new(|i| Value::Int(cells.value(i)))
        }
        ColumnType::Decimal => {
            let cells = array.as_primitive::<Decimal128Type>();
            let scale = u32::try_from(cells.scale()).map_err(|e| e.to_string())?;
            Box::new(move |i| Value::Decimal(Decimal::new(cells.value(i), scale)))
        }
        ColumnType::Float => {
            let cells = array.as_primitive::<Float64Type>();
            Box::new(|i| Value::Float(cells.value(i)))
        }
        ColumnType::Date => {
            let cells = array.as_primitive::<Date32Type>();
            Box::new(|i| Value::Date(cells.value(i)))
        }
        ColumnType::Timestamp => {
            let cells = array.as_primitive::<TimestampMicrosecondType>();
            Box::new(|i| Value::Timestamp(cells.value(i)))
        }
        ColumnType::Text | ColumnType::Empty => {
            let cells = array.as_string::<i32>();
            Box::new(|i| Value::Text(cells.value(i).to_string()))
        }
    };
    Ok((0..array.len())
        .map(|i| {
            if array.is_null(i) {
                Value::Null
            } else {
                cell(i)
            }
        })
        .collect())
}
