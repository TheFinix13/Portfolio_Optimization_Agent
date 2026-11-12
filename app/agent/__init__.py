"""Paper portfolio agent: evidence, monitors, typed proposals, scoring.

Observe -> evaluate -> propose -> approve -> record, as set out in the
decision log (``portfolio-agent-decision-log-2026-10.md``, sections
2 and 3). Nothing in this package places an order or calls a broker: a
proposal is a record, an approval is a record, and execution stays manual in
the broker app.
"""
