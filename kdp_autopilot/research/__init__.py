"""Market intelligence (Phase 2): research input, validation, scoring and reports.

Pure logic only: no UI and no database sessions here. Database work lives in
``kdp_autopilot.services.research`` and ``kdp_autopilot.services.opportunities``.

Compliance rules built in:
* Nothing here contacts Amazon. Amazon.com URLs supplied by the owner are
  parsed locally (ASIN and canonical link) and stored as evidence; the page
  is never fetched.
* Only book metadata is accepted. Review text, book descriptions and interior
  content are rejected.
* No sales figures are produced. Best Sellers Rank is used only as a relative
  demand indicator and is labelled as such.
"""
