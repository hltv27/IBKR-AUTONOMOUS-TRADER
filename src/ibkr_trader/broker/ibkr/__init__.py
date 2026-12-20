"""IBKR adapter built on the official TWS API (`ibapi`), installed separately.

`translator` does not import `ibapi`; `client` imports it lazily, only when a
real connection is created.
"""
