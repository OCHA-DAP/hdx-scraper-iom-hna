# 0006: Exclude countries whose ISP makes admin 2 survey data sensitive

## Status

Accepted — 2026-12-14

## Context

HDXPIPE-182, comments 313887, 314067 and 314249:

> aggregated survey data at admin level 2 is medium sensitive in at least 10 more contexts/ISPs and
> not just Sudan (this was just the sample i reviewed)

IOM has not replied and Jos Berens is being consulted. The API is already public and we publish to
HDX stage only. Aggregating to admin 1 ourselves is unattractive: the indicators are survey
estimates and we have no sample weights.

## Decision

- `excluded_countries` in `project_configuration.yaml` lists ISO3 codes that `get_country_years`
  drops with a warning. It starts with SDN and is extended as the other ISP contexts are identified.
- Excluded countries' existing datasets are not touched by the pipeline and must be made private
  or deleted by hand.

## Consequences

- Lifting the exclusion is a config change once IOM or Jos confirm admin 2 can be published.
- If the ISPs require admin 1 data, IOM would need to supply it.
