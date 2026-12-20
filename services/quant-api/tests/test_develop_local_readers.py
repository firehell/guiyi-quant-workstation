import pytest

from app.api.workstation_settings import ARCHIVE_READER, READER
from app.market_develop import validate_readers


def test_local_preview_accepts_the_two_native_reader_formats():
    validate_readers({})
    validate_readers({
        READER: 'host=localhost dbname=simulation user=reader',
        ARCHIVE_READER: 'postgresql+psycopg://reader@127.0.0.1:5544/guiyi_newow_backtest',
    })


@pytest.mark.parametrize('key, value', [
    (READER, 'host=localhost hostaddr=192.0.2.1'),
    (READER, 'host=localhost service=other'),
    (READER, 'invalid-value'),
    (ARCHIVE_READER, 'postgresql+psycopg://reader@example.invalid:5544/guiyi_newow_backtest'),
    (ARCHIVE_READER, 'postgresql+psycopg://reader@localhost:5432/guiyi_newow_backtest'),
    (ARCHIVE_READER, 'postgresql+psycopg://reader@localhost:5544/guiyi_newow_backtest?host=other'),
])
def test_preview_rejects_invalid_readers_without_disclosing_configuration(key, value):
    with pytest.raises(SystemExit) as error:
        validate_readers({key: value})
    assert error.value.code == 'DEVELOP_LOCAL_READER_REQUIRED'
