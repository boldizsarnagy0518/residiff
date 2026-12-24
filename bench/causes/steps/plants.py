"""The OPSD list, with units put together to plants the way the project's own collect() does it."""

import powerplantmatching as pm

units = pm.data.OPSD()
plants = pm.cleaning.aggregate_units(units, dataset_name="OPSD")
plants.to_csv("/work/result.csv", index=False)
print(len(units), "units,", len(plants), "plants")
