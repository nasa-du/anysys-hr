"""Payroll calculation package.

The pure kernel lives in ``kernel`` and imports no SQLAlchemy or FastAPI code.
``context``, ``attendance_source``, ``persistence``, and ``runner`` are the
database adapter and may use the ORM.
"""
