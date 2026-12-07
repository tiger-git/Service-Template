import atexit

from psycopg_pool import ConnectionPool
from psycopg.rows import dict_row

from core.init_config import configure


postgres_pool = ConnectionPool(
    configure.postgres_url,
    kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    open=True,
)

atexit.register(postgres_pool.close)