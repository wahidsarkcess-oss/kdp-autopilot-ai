"""Phase 7 business analytics: KDP report parsing, royalty calculations, aggregation and exports.

Pure logic with no database or Streamlit imports. The services in
``kdp_autopilot.services.sales`` store the results; ``kdp_autopilot.ui.analytics_pages``
shows them.

Rules kept throughout:
* A blank or unreadable cell stays unknown (``None``); it is never read as zero.
* Royalties from KDP's reports are estimates; payments are kept apart as paid.
* Money is held as integer micro-units (1 unit of currency = 1,000,000) so sums are exact.
* Amounts in different currencies are never added together or converted.
"""
