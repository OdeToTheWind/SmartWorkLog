"""MongoDB connection. `db` is a proxy so tests (and tools) can swap the database with use()."""
from motor.motor_asyncio import AsyncIOMotorClient
from worklog.config import DB_NAME, MONGO_URL

client = AsyncIOMotorClient(MONGO_URL)


class _DBProxy:
    """Forwards attribute and item access to the active database (swap it with use())."""
    _target = client[DB_NAME]

    def __getattr__(self, name):
        return getattr(_DBProxy._target, name)

    def __getitem__(self, name):
        return _DBProxy._target[name]


def use(database):
    """Point every module at another database (tests use an in-memory one)."""
    _DBProxy._target = database


def current():
    return _DBProxy._target


db = _DBProxy()
