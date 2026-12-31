import pathlib, sys
sys.path[:0] = [str(pathlib.Path(__file__).parent), str(pathlib.Path(__file__).parent.parent)]
import pytest
from fakes import STATION
from ham891 import guard


@pytest.fixture(autouse=True)
def rules():
    """Each test starts with the rules of the station these tests were written for: General, 40 and 20 m."""
    guard.use(STATION); yield; guard.use(STATION)
