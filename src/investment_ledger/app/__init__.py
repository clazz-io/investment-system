"""Application service layer.

Adapters (CLI, web) call the use cases here; the layer itself only depends on
the domain modules and sqlite3, never on a web framework. See
docs/web-design.md §6 for the contract this package implements.
"""
