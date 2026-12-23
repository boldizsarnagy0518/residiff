"""Writes one table as CSV or Parquet. A column is a pair (values, missing mask)."""

import csv
from decimal import Decimal

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq


def write_parquet(path, columns, rows):
    arrays = {name: pa.array(values[rows], mask=missing[rows]) for name, (values, missing) in columns.items()}
    pq.write_table(pa.table(arrays), path.with_suffix(".parquet"))


def write_csv(path, columns, rows):
    texts = []
    for values, missing in columns.values():
        cells = csv_text(values[rows])
        texts.append(["" if gone else cell for cell, gone in zip(cells, missing[rows].tolist())])
    with open(path.with_suffix(".csv"), "w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(zip(*texts))


def csv_text(values):
    """Equal values always get equal text, whatever else is in the column."""
    if values.dtype.kind == "f":
        return [number_text(repr(value)) for value in values.tolist()]
    if values.dtype.kind == "i":
        return [str(value) for value in values.tolist()]
    if values.dtype == np.dtype("datetime64[D]"):
        return np.datetime_as_string(values).tolist()
    if values.dtype.kind == "M":
        return [s.replace("T", " ").removesuffix(".000000") for s in np.datetime_as_string(values, unit="us").tolist()]
    return values.tolist()


def number_text(text):
    return format(Decimal(text), "f") if "e" in text else text
