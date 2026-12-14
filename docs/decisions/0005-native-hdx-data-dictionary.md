# 0005: Native HDX data dictionary with derived labels

## Status

Accepted — 2026-12-04

Supersedes the data dictionary CSV part of 0002.

## Context

The first version published a separate data dictionary CSV (`iom_dtm_hna_data_dictionary.csv`)
alongside the yearly CSVs. HDX supports a native data dictionary on each resource
(`hdx_data_dictionary`), which requires a non-empty `field`, `label` and `description` per column.
The `catalog` endpoint gives indicator names, descriptions and data types but no human-readable
labels.

## Decision

- Each yearly resource carries a native data dictionary built from the `catalog` endpoint. The
  separate CSV is dropped.
- Labels are derived from column names by rules in `Pipeline.get_label` (dropping prefixes such as
  `hh`, `meta` and question codes).
- Catalog data types map to HDX types (Float and Integer to numeric, String to text, Date to date).
- Columns missing from the catalog are left out of the dictionary, since HDX requires a
  description. `check_columns` warns about them.

## Consequences

- Labels are heuristic. Two columns could produce the same label. Uniqueness is only tested on the
  MOZ 2025 columns.
- A catalog `data_type` outside the four mapped types raises `KeyError` and skips the country.
- Dictionaries follow the catalog, so new indicators appear once IOM adds them to it.
