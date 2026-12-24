//! The Python module `residiff`. It only passes values to the Rust library and back.

use std::path::PathBuf;

use pyo3::create_exception;
use pyo3::exceptions::PyException;
use pyo3::prelude::*;

create_exception!(
    residiff,
    ResidiffError,
    PyException,
    "The files could not be compared."
);

/// The result of a comparison. `print(report)` shows the same text as the command line program.
#[pyclass(frozen)]
struct Report {
    report: residiff_core::Report,
}

#[pymethods]
impl Report {
    /// True if there is no difference at all.
    #[getter]
    fn is_equal(&self) -> bool {
        self.report.is_equal()
    }

    /// The report as JSON text, the same as `residiff --json`.
    fn to_json(&self) -> String {
        self.report.to_json()
    }

    /// The report as Python dictionaries and lists.
    ///
    /// `'py` is the time during which this thread may use Python objects. The result lives in Python, so
    /// it is tied to that.
    fn to_dict<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        py.import("json")?
            .call_method1("loads", (self.report.to_json(),))
    }

    fn __str__(&self) -> String {
        self.report.to_text()
    }

    fn __repr__(&self) -> String {
        let rows = &self.report.rows;
        format!(
            "<residiff.Report: {} rows changed, {} unexplained, {} added, {} removed>",
            rows.changed, rows.unexplained, rows.added, rows.removed
        )
    }
}

/// Compares two CSV or Parquet files. `key` is one column name or a list of names. `delimiter` is the
/// character between the columns of CSV files; without it, comma or semicolon is found out for each file.
#[pyfunction]
#[pyo3(signature = (old, new, key, *, examples = 5, memory_mb = 1024, delimiter = None))]
fn compare(
    py: Python<'_>,
    old: PathBuf,
    new: PathBuf,
    key: Key,
    examples: usize,
    memory_mb: u64,
    delimiter: Option<char>,
) -> PyResult<Report> {
    let key = match key {
        Key::One(name) => vec![name],
        Key::Many(names) => names,
    };
    let options = residiff_core::Options {
        examples,
        memory_mb,
        delimiter,
    };
    // `detach` lets other Python threads run while the comparison works.
    py.detach(|| residiff_core::compare(&old, &new, &key, &options))
        .map(|report| Report { report })
        .map_err(|error| ResidiffError::new_err(error.to_string()))
}

#[derive(FromPyObject)]
enum Key {
    One(String),
    Many(Vec<String>),
}

#[pymodule]
fn residiff(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Report>()?;
    module.add_function(wrap_pyfunction!(compare, module)?)?;
    module.add("ResidiffError", module.py().get_type::<ResidiffError>())?;
    module.add("__version__", env!("CARGO_PKG_VERSION"))
}
