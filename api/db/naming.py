"""Constraint names per ADR-0009 rule 11, used by migrations and, later, the models."""

from sqlalchemy import MetaData

NAMING_CONVENTION = {
    "pk": "%(table_name)s_pkey",
    "fk": "%(table_name)s_%(column_0_N_name)s_fk",
    "uq": "%(table_name)s_%(column_0_N_name)s_uq",
    "ix": "%(table_name)s_%(column_0_N_name)s_idx",
    "ck": "%(table_name)s_%(constraint_name)s_ck",
}

metadata = MetaData(naming_convention=NAMING_CONVENTION)
