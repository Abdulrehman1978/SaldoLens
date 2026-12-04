from contextlib import contextmanager


@contextmanager
def ledger_transaction(db, immediate=False):
    """Allow approved commands to participate in an enclosing ledger transaction."""
    if db.in_transaction:
        yield
    else:
        with db:
            if immediate:db.execute('BEGIN IMMEDIATE')
            yield
