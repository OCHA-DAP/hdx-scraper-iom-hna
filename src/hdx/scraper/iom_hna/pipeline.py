#!/usr/bin/python
"""IOM DTM HNA scraper"""

import logging
import re

from hdx.api.configuration import Configuration
from hdx.api.utilities.hdx_error_handler import HDXErrorHandler
from hdx.data.dataset import Dataset
from hdx.data.hdxobject import HDXError
from hdx.location.adminlevel import AdminLevel
from hdx.location.country import Country
from hdx.pipelineutils.hapi_admins import complete_admins
from hdx.utilities.dateparse import parse_date_range
from hdx.utilities.retriever import Retrieve
from hdx.utilities.text import normalise

logger = logging.getLogger(__name__)

_PIPELINE = "IOM HNA"

_DATA_TYPES = {
    "Float": "numeric",
    "Integer": "numeric",
    "String": "text",
    "Date": "date",
}


class Pipeline:
    def __init__(
        self,
        configuration: Configuration,
        retriever: Retrieve,
        tempdir: str,
        error_handler: HDXErrorHandler,
        api_key: str | None = None,
    ):
        self._configuration = configuration
        self._retriever = retriever
        self._tempdir = tempdir
        self._error_handler = error_handler
        # Only sent to the HNA API, not to other hosts such as HDX
        self._api_headers = {"Ocp-Apim-Subscription-Key": api_key}
        self._admins = []

    def setup_admins(self) -> None:
        """Set up admin 1 and 2 p-codes from the global p-codes dataset"""
        for admin_level in (1, 2):
            admin = AdminLevel(admin_level=admin_level, retriever=self._retriever)
            admin.setup_from_url()
            admin.load_pcode_formats()
            self._admins.append(admin)

    def get_country_years(self) -> dict[str, list[str]]:
        """Get the years available for each country, newest first"""
        data = self._retriever.download_json(
            self._configuration["COUNTRY_LIST_URL"], headers=self._api_headers
        )["result"]
        excluded = self._configuration["excluded_countries"]
        country_years = {}
        for country in data:
            if country["admin0Pcode"] in excluded:
                logger.warning(f"Excluding {country['admin0Pcode']} (ISP sensitivity)")
                continue
            years = [year.strip() for year in country["years"].split(",")]
            country_years[country["admin0Pcode"]] = sorted(years, reverse=True)
        return country_years

    def get_catalog(self) -> list[dict]:
        """Get the data dictionary describing each indicator column"""
        catalog = self._retriever.download_json(
            self._configuration["CATALOG_URL"], headers=self._api_headers
        )
        return catalog + self._configuration["catalog_additions"]

    def get_admin2_data(self, iso3: str, year: str) -> list[dict]:
        """Get all pages of admin 2 data for a country and year. Returns an
        empty list if the API reports an error, so that a year is never
        published with partial data."""
        rows = []
        page = 1
        while True:
            url = self._configuration["ADMIN2_URL"].format(
                iso3=iso3, year=year, page=page
            )
            response = self._retriever.download_json(
                url,
                filename=f"admin2_{iso3.lower()}_{year}_page_{page}.json",
                headers=self._api_headers,
            )
            if not response.get("isSuccess"):
                self._error_handler.add_message(
                    _PIPELINE,
                    iso3,
                    f"{year} page {page} failed: {response.get('errorMessages')}",
                )
                return []
            result = response["result"]
            rows.extend(result["data"])
            if not result["pagination"]["hasNextPage"]:
                break
            page += 1
        if not rows:
            self._error_handler.add_message(
                _PIPELINE, iso3, f"No data for {year}", message_type="warning"
            )
        return rows

    def check_columns(
        self, iso3: str, year: str, row: dict, indicator_names: set[str]
    ) -> None:
        """Log any difference between the data columns and the data dictionary"""
        columns = set(row)
        for column in sorted(columns - indicator_names):
            self._error_handler.add_message(
                _PIPELINE,
                iso3,
                f"{year} column {column} not in data dictionary",
                message_type="warning",
            )
        for indicator_name in sorted(indicator_names - columns):
            self._error_handler.add_message(
                _PIPELINE,
                iso3,
                f"{year} data dictionary indicator {indicator_name} not in data",
                message_type="warning",
            )

    @staticmethod
    def get_empty_categories(rows: list[dict], catalog: list[dict]) -> list[str]:
        """Get the catalog categories whose indicator columns are empty in every
        row, in catalog order"""
        columns_by_category = {}
        for indicator in catalog:
            columns_by_category.setdefault(indicator["indicator_category"], []).append(
                indicator["indicator_name"]
            )
        return [
            category
            for category, columns in columns_by_category.items()
            if not any(
                row.get(column) not in (None, "") for row in rows for column in columns
            )
        ]

    def get_partial_categories(
        self, rows: list[dict], catalog: list[dict], empty_categories: list[str]
    ) -> list[str]:
        """Get the catalog categories that have values in only some of the rows of
        a population group, as "category (filled of total group rows)" """
        strata_column = self._configuration["strata_column"]
        columns_by_category = {}
        for indicator in catalog:
            if indicator["indicator_category"] not in empty_categories:
                columns_by_category.setdefault(
                    indicator["indicator_category"], []
                ).append(indicator["indicator_name"])
        partial = []
        for category, columns in columns_by_category.items():
            totals = {}
            filled = {}
            for row in rows:
                stratum = row[strata_column]
                totals[stratum] = totals.get(stratum, 0) + 1
                if any(row.get(column) not in (None, "") for column in columns):
                    filled[stratum] = filled.get(stratum, 0) + 1
            for stratum, total in totals.items():
                if filled.get(stratum, 0) < total:
                    partial.append(
                        f"{category} ({filled.get(stratum, 0)} of {total} "
                        f"{stratum} rows)"
                    )
        return partial

    def get_caveats(
        self,
        iso3: str,
        empty_categories: dict[str, list[str]],
        partial_categories: dict[str, list[str]],
    ) -> str:
        """Get the general caveats, then any for the country and any
        indicator categories with no values in a year"""
        caveats = [self._configuration["caveats"].strip()]
        country_caveats = self._configuration["country_caveats"].get(iso3)
        if country_caveats:
            caveats.append(country_caveats.strip())
        if empty_categories:
            lines = [
                f"- {year}: {', '.join(categories)}"
                for year, categories in empty_categories.items()
            ]
            caveats.append(
                "These indicator categories have no values in any row:\n"
                + "\n".join(lines)
            )
        if partial_categories:
            lines = [
                f"- {year}: {', '.join(categories)}"
                for year, categories in partial_categories.items()
            ]
            caveats.append(
                "These indicator categories have values for only some rows:\n"
                + "\n".join(lines)
            )
        return "\n\n".join(caveats)

    def check_provider_pcodes(self, iso3: str, year: str, rows: list[dict]) -> None:
        """Warn if a no_pcode_countries year's admin 2 p-codes look like they now
        come from the current COD, i.e. their current COD names match the
        provider's names"""
        columns = self._configuration["provider_admin_columns"]
        pcode_to_name = self._admins[1].pcode_to_name
        provider_pcodes = {
            (row[columns["admin2_pcode"]], row[columns["admin2_name"]])
            for row in rows
            if row[columns["admin2_pcode"]] and row[columns["admin2_name"]]
        }
        if not provider_pcodes:
            return
        matches = sum(
            normalise(pcode_to_name.get(pcode, "")) == normalise(name)
            for pcode, name in provider_pcodes
        )
        if (
            matches / len(provider_pcodes)
            >= self._configuration["current_cod_match_threshold"]
        ):
            self._error_handler.add_message(
                _PIPELINE,
                iso3,
                f"{year} p-codes match the current COD ({matches} of "
                f"{len(provider_pcodes)}). Review no_pcode_countries",
                message_type="warning",
            )

    def get_standard_pcodes(self, iso3: str, row: dict) -> list[str]:
        """Get admin 1 and 2 p-codes from the current COD"""
        columns = self._configuration["provider_admin_columns"]
        provider_names = [
            row[columns["admin1_name"]] or "",
            row[columns["admin2_name"]] or "",
        ]
        if (
            iso3 in self._configuration["no_pcode_countries"]
            or provider_names[1] in self._configuration["no_pcode_admin_names"]
        ):
            return ["", ""]
        pcodes = [
            row[columns["admin1_pcode"]] or "",
            row[columns["admin2_pcode"]] or "",
        ]
        _, warnings = complete_admins(
            self._admins, iso3, provider_names, pcodes, ["", ""]
        )
        for warning in warnings:
            self._error_handler.add_message(
                _PIPELINE, iso3, warning, message_type="warning"
            )
        if not pcodes[1]:
            self._error_handler.add_message(
                _PIPELINE,
                iso3,
                f"No admin 2 p-code for {provider_names[0]}/{provider_names[1]}",
                message_type="warning",
            )
        return pcodes

    def process_row(self, iso3: str, row: dict) -> dict:
        """Keep the provider's columns and add standard p-code and date columns
        after the provider's admin 2 p-code column"""
        pcodes = self.get_standard_pcodes(iso3, row)
        startdate, enddate = parse_date_range(
            str(row[self._configuration["year_column"]])
        )
        standard_values = {
            "admin1_pcode": pcodes[0],
            "admin2_pcode": pcodes[1],
            "reference_period_start": startdate.strftime("%Y-%m-%d"),
            "reference_period_end": enddate.strftime("%Y-%m-%d"),
        }
        insert_after = self._configuration["provider_admin_columns"]["admin2_pcode"]
        new_row = {}
        for key, value in row.items():
            if isinstance(value, str):
                value = value.strip()
            new_row[key] = value
            if key == insert_after:
                for column in self._configuration["standard_columns"]:
                    new_row[column] = standard_values[column]
        return new_row

    def get_label(self, column: str) -> str:
        """Derive a readable data dictionary label from a column name"""
        configuration = self._configuration
        if column in configuration["label_overrides"]:
            return configuration["label_overrides"][column]
        prefix = ""
        for column_prefix, label_prefix in configuration["label_prefixes"].items():
            if column.startswith(column_prefix):
                prefix = label_prefix
                column = column[len(column_prefix) :]
                break
        drop = configuration["label_drop_words"]
        words = [
            configuration["label_words"].get(word, word)
            for word in column.split("_")
            if word not in drop and not re.fullmatch(r"[mi]\d{4,5}", word)
        ]
        rest = re.sub(r"(\d+) plus", r"\1+", " ".join(words))
        rest = re.sub(r"(\d+) (\d+)", r"\1-\2", rest)
        if not prefix:
            return rest[:1].upper() + rest[1:]
        return f"{prefix} {rest}" if rest else prefix

    def get_data_dictionary(
        self, columns: list[str], catalog: list[dict]
    ) -> list[dict]:
        """Get HDX data dictionary column definitions, in column order, for the
        columns that are in the catalog"""
        indicators = {indicator["indicator_name"]: indicator for indicator in catalog}
        return [
            {
                "field": column,
                "label": self.get_label(column),
                "description": indicators[column]["description"],
                "data_type": _DATA_TYPES[indicators[column]["data_type"]],
            }
            for column in columns
            if column in indicators
        ]

    def generate_dataset(
        self, iso3: str, years: list[str], catalog: list[dict]
    ) -> Dataset | None:
        country_name = Country.get_country_name_from_iso3(iso3)
        dataset_name = f"{iso3.lower()}-iom-dtm-household-needs-assessment"
        dataset = Dataset(
            {
                "name": dataset_name,
                "title": f"{country_name} - IOM DTM Household Needs Assessment",
            }
        )
        try:
            dataset.add_country_location(iso3)
        except HDXError:
            logger.error(f"Couldn't find country {iso3}, skipping")
            return None
        dataset.add_tags(self._configuration["tags"])
        dataset.set_subnational(True)

        indicator_names = {indicator["indicator_name"] for indicator in catalog}
        dataset_years = []
        empty_categories = {}
        partial_categories = {}
        for year in years:
            rows = self.get_admin2_data(iso3, year)
            if not rows:
                continue
            if iso3 in self._configuration["no_pcode_countries"]:
                self.check_provider_pcodes(iso3, year, rows)
            rows = [self.process_row(iso3, row) for row in rows]
            self.check_columns(iso3, year, rows[0], indicator_names)
            categories = self.get_empty_categories(rows, catalog)
            if categories:
                empty_categories[year] = categories
            partial = self.get_partial_categories(rows, catalog, categories)
            if partial:
                partial_categories[year] = partial
            filename = f"{iso3.lower()}_iom_dtm_hna_{year}.csv"
            _, results = dataset.generate_resource(
                folder=self._tempdir,
                filename=filename,
                rows=rows,
                resourcedata={
                    "name": filename,
                    "description": f"{country_name} IOM DTM Household Needs "
                    f"Assessment {year} indicators by admin 2 and population group",
                    "p_coded": iso3 not in self._configuration["no_pcode_countries"],
                },
                headers=list(rows[0]),
                encoding="utf-8-sig",
            )
            results["resource"].set_hdx_data_dictionary(
                self.get_data_dictionary(list(rows[0]), catalog)
            )
            dataset_years.append(year)
        if not dataset_years:
            logger.error(f"No data for {iso3}, skipping")
            return None

        dataset["caveats"] = self.get_caveats(
            iso3, empty_categories, partial_categories
        )
        startdate, _ = parse_date_range(min(dataset_years))
        _, enddate = parse_date_range(max(dataset_years))
        dataset.set_time_period(startdate, enddate)
        return dataset
