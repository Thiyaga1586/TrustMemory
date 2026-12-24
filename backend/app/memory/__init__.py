"""Member 2: collective memory (SQLite repository, lifecycle, retrieval, trust, conflicts).

This package is owned by Member 2. It depends on Member 1's frozen shared contracts
(``backend.app.contracts``) and port error types (``backend.app.ports``) but never
modifies them. Orchestration reaches it only through ``MemoryPort``.
"""
