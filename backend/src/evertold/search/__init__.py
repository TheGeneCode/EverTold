"""Search: finding a memory by what it says, without ever widening who may read it.

The package is split so the risky part is small. `query` turns typing into a MATCH
expression, `highlight` and `ranking` are pure functions with no database at all, and
`service` is the only module that touches SQL — which is the only module that can leak.
"""
