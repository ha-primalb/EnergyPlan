from datetime import date, timedelta
from test_tge import mod
fixing_url = mod.fixing_url
parse_fixing = mod.parse_fixing


def test_archive_url_uses_session_day():
    assert fixing_url(date(2026, 12, 29)).endswith('dateShow=28-12-2026&type=1')
    assert fixing_url(date(2027, 1, 1)).endswith('dateShow=31-12-2026&type=1')


def test_parse_selected_delivery_date_only():
    rows = ''.join(f'<tr><td>2026-12-29_H{i:02d}</td><td>60</td><td>{i},50</td></tr>' for i in range(1, 25))
    rows += '<tr><td>2026-12-30_H01</td><td>60</td><td>9999</td></tr>'
    values = parse_fixing('<table>'+rows+'</table>', date(2026, 12, 29))
    assert len(values) == 24
    assert values[1] == 1.5
    assert values[24] == 24.5


def test_incomplete_archive_rejected():
    import pytest
    with pytest.raises(ValueError, match='Incomplete Fixing I'):
        parse_fixing('<table><tr><td>2026-12-29_H01</td><td>60</td><td>1</td></tr></table>', date(2026, 12, 29))
