"""Published source editions for the European historical map."""

REGIS_VERSION = "regis-rethm-2026-v1"
REGIS_EDITIONS = {1870: 1872, 1880: None, 1890: None, 1900: None, 1910: None, 1920: None, 1930: None,
                  1938: 1940, 1950: 1952, 1960: None, 1970: None, 1980: None, 1990: None, 2000: None,
                  2010: None, 2020: None}
REGIS_CREDIT = {
    "name": "Schweikart et al. · REGIS / REThM",
    "url": "https://doi.org/10.1007/978-3-032-14932-9_3",
    "sourcesUrl": "https://link.springer.com/content/pdf/10.1007/978-3-032-14932-9.pdf#page=94",
    "edition": "Springer supplement, January 2026",
    "license": "CC BY-NC 4.0",
    "licenseUrl": "https://creativecommons.org/licenses/by-nc/4.0/",
    "simplified": True,
}
SPAIN_VERSION = "mapspainhist-1-0-0-v1"
SPAIN_YEARS = (1900, 1910, 1920, 1930, 1940, 1950, 1960, 1970, 1981, 1991, 2001)
SPAIN_DISTRICT_YEARS = (1900, 1910, 1920, 1930)
SPAIN_MUNICIPAL_VERSION = "mapspainhist-municipal-1-0-0-v1"
# Modern INE province groupings provide viewports and download partitions.
# No historical administrative continuity is implied by these groups.
SPAIN_MUNICIPAL_GROUPS = (
    ("andalusia", "Andalucía", "01", "04 11 14 18 21 23 29 41"),
    ("aragon", "Aragón", "02", "22 44 50"),
    ("asturias", "Asturias", "03", "33"),
    ("balearic-islands", "Illes Balears", "04", "07"),
    ("canary-islands", "Canarias", "05", "35 38"),
    ("cantabria", "Cantabria", "06", "39"),
    ("castile-and-leon", "Castilla y León", "07", "05 09 24 34 37 40 42 47 49"),
    ("castile-la-mancha", "Castilla-La Mancha", "08", "02 13 16 19 45"),
    ("catalonia", "Catalunya", "09", "08 17 25 43"),
    ("valencia", "Comunitat Valenciana", "10", "03 12 46"),
    ("extremadura", "Extremadura", "11", "06 10"),
    ("galicia", "Galicia", "12", "15 27 32 36"),
    ("madrid", "Madrid", "13", "28"),
    ("murcia", "Murcia", "14", "30"),
    ("navarre", "Navarra", "15", "31"),
    ("basque-country", "País Vasco / Euskadi", "16", "01 20 48"),
    ("la-rioja", "La Rioja", "17", "26"),
    ("ceuta", "Ceuta", "18", "51"),
    ("melilla", "Melilla", "19", "52"),
)
SPAIN_CREDIT = {
    "name": "Pau Vall Prat · Historical municipal boundaries of Spain",
    "url": "https://doi.org/10.5281/zenodo.23663208",
    "sourcesUrl": "https://pauvallprat.github.io/mapSpainHist/",
    "edition": "mapSpainHist 1.0.0",
    "license": "CC BY 4.0",
    "licenseUrl": "https://creativecommons.org/licenses/by/4.0/",
    "simplified": True,
}
HALC_VERSION = "halc-low-countries-15-v1"
HALC_CREDIT = {
    "name": "Rombert Stapel · Historical Atlas of the Low Countries",
    "url": "https://doi.org/10.34894/BTKFHV",
    "sourcesUrl": "https://doi.org/10.1163/24523666-bja10033",
    "edition": "IISH Data Collection V15.0",
    "license": "CC BY-SA 4.0",
    "licenseUrl": "https://creativecommons.org/licenses/by-sa/4.0/",
    "simplified": True,
}
