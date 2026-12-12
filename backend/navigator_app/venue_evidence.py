"""Dated external context for a POD record. Never derive survival from a coordinate."""

# The scope is a specific instrument, not all instruments at these coordinates.
# Display as cited supplementary evidence, never as a new POD assertion.
_REPORTS = {
    "FTJR-30J3-3": ("destruction", 1945, "https://www.frauenkirche-dresden.de/architektur"),
    "2HG3-YJ9G-G": ("destruction", 2020, "https://pop.culture.gouv.fr/notice/palissy/PM44001668"),
    "35YK-7Z8N-N": ("loss", 2024, "https://inventaire-des-orgues.fr/detail/orgue-saint-omer-eglise-de-limmaculee-conception-fr-62765-ssome-immacu1-x/"),
    "0E6S-R2YB-B": ("dismantling", None, "https://www.wroclaw.pl/kultura/organy-sauera-remont-wroclaw-koszt"),
    "F2KC-DRCJ-J": ("relocation", None, "https://johnian.joh.cam.ac.uk/news/international-musicians-headlined-celebrations-for-new-chapel-organ/"),
    "P8ED-SCWS-S": ("replacement", 2008, "https://npor.org.uk/survey/R01566"),
}


def reported_organ_ids(version):
    return tuple("MDVS:ENTY:" + token for token in _REPORTS) if version == "1.6.0" else ()


def venue_report(identifier, version):
    if version != "1.6.0" or not identifier:
        return {}
    info = _REPORTS.get(identifier.removeprefix("MDVS:ENTY:"))
    if not info:
        return {}
    kind, year, url = info
    return {"venueReport": {"kind": kind, "year": year, "url": url, "basis": "external_reference"}}


def precision_label(precision, fallback=False):
    if precision == "source_grid_cell":
        return "Source-grid position"
    if fallback or precision == "locality":
        return "Approximate locality"
    if precision in ("venue", "exact_venue"):
        return "Documented venue"
    return "Recorded position"
