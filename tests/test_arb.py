import os, sys
import pandas as pd

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import arb, match, refresh
from months import slug_month


def fx(name):
    return open(os.path.join(HERE, "fixtures", name)).read()


def test_dates_including_listing_typos():
    assert arb.parse_date("Final Decision and Order (ARB June 24, 2015) PDF")[:2] == ("2015-06-24", "ARB")
    assert arb.parse_date("(ARB Sept. 29, 2026)")[0] == "2026-09-29"
    assert arb.parse_date("Decision & Order (Sec'y May 1, 1996)")[:2] == ("1996-05-01", "Sec'y")
    assert arb.parse_date("Decision and Order (Nov. 12, 2024) PDF")[:2] == ("2024-11-12", None)
    assert arb.parse_date("(ARB Jan.22, 2025)")[0] == "2025-01-22"
    assert arb.parse_date("(ARB Nov, 16, 2020)")[0] == "2020-11-16"
    assert arb.parse_date("(ARB May 30,2008)")[0] == "2008-05-30"
    assert arb.parse_date("(ARB ;Apr. 20, 2021)")[0] == "2021-04-20"
    assert arb.parse_date("Petition for Reviw Without Prejudice ARB July 26, 2011) PDF")[0] == "2011-07-26"
    # broken in the listing: left empty, not guessed
    assert arb.parse_date("(ARB July 28, 202)(per curiam)")[0] is None
    assert arb.parse_date("(ARB ay 17, 2000)")[0] is None


def test_strip_dockets():
    assert arb.strip_dockets("ARB Nos. 99-073 to 99-088 AAA Striping Service Co.") == "AAA Striping Service Co."
    assert arb.strip_dockets("ARB No. 2026-0047 3M Company") == "3M Company"
    assert arb.strip_dockets("ALJ No. 1995-TSC-5 and 6 Acord v. Arco Alaska, Inc.") == "Acord v. Arco Alaska, Inc."
    assert arb.strip_dockets("ARB No. 03-086, ALJ No. 1997-MSP-9-P Zappala Farms") == "Zappala Farms"
    assert arb.strip_dockets("ARB Nos. 2024-0049, -0050, ALJ No. 2016-ERA-00012 Booker v. X") == "Booker v. X"


def test_name_page():
    rows, skipped = arb.parse_name_page(fx("name_page.html"), "ARBLIST_A-H")
    assert skipped == []
    assert len(rows) == 6
    r = rows[0]
    assert (r["arb_numbers"], r["alj_numbers"], r["decision_date"]) == ("14-021", "2013-SCA-4", "2015-06-24")
    assert r["parties"] == "Administrator, Wage and Hour Div., USDOL v. 5 Star Forestry, LLC"
    assert r["indexed_name"] == "5 Star Forestry, LLC"
    # caption and decision in one paragraph, split at <br>
    b = [x for x in rows if x["arb_numbers"] == "12-075"][0]
    assert b["parties"] == "Barrett v. Shuttle America" and b["decision_title"] == "Final Decision and Order"
    # a line that is only "PDF": date and title come from the caption
    d = rows[-1]
    assert (d["decision_date"], d["decision_title"]) == ("2003-06-30", "Final Decision & Order")
    assert d["parties"] == "Dierkes v. West Linn-Wilsonville School District"
    # the listing puts Brault's 2007 decision under Braun's caption; we keep what the listing says
    br = [x for x in rows if x["decision_date"] == "2007-10-31"][0]
    assert br["parties"].startswith("Braun")
    assert arb.file_arb_number(br["doc_urls"][0]) not in arb.caption_arb_numbers(br["caption"])


def test_doc_keys_and_twins():
    a = arb.doc_key("/sites/dolgov/files/OALJ/PUBLIC/ARB/DECISIONS/ARB_DECISIONS/ERA/2024-0049-ERAP.pdf")
    b = arb.doc_key("https://www.oalj.dol.gov/PUBLIC/ARB/DECISIONS/ARB_DECISIONS/ERA/2024-0049-ERAP.PDF")
    assert a == b
    k = arb.doc_key("https://www.oalj.dol.gov/PUBLIC/ARB/DECISIONS/ARB_DECISIONS/ERA/17_053.ERAP.PDF")
    assert k.replace(".pdf", "_slip_op.pdf") in arb.twin_keys(k)
    assert k.replace(".pdf", ".htm") in arb.twin_keys(k)
    assert arb.program_from_url("https://x/PUBLIC/ARB/DECISIONS/ARB_DECISIONS/SOX/09_076.SOXP.PDF") == "SOX"


def test_arb_numbers():
    assert arb.file_arb_number("https://x/SOX/2024-0049-ERAP.pdf") == (24, 49)
    assert arb.file_arb_number("https://x/FRS/16_0085.FRSP_SLIP_OP.PDF") == (16, 85)
    assert arb.file_arb_number("https://x/SOX/09_076.SOXP.PDF") == (9, 76)
    assert arb.file_arb_number("https://x/ERA/1996ERA10P.PDF") is None
    assert arb.caption_arb_numbers("ARB Nos. 15-032, -033, ALJ No. 2014-LCA-8") == {(15, 32), (15, 33)}
    assert arb.caption_arb_numbers("ARB No. 2018-0020") == {(18, 20)}


def test_month_pages():
    e26 = arb.parse_month_page(fx("month_2026_09.html"))
    first = e26[0]
    assert first["url"].endswith("2024-0049-ERAP.pdf")
    assert arb.parse_date(match.head(first["block"]))[0] == "2026-09-29"
    # 2017 pages put "PDF (slip opinion)" on its own line; the citation is found in the block above
    e17 = arb.parse_month_page(fx("month_2017_01.html"))
    assert e17 and all(arb.parse_date(match.head(e["block"]))[0] for e in e17[:10])
    assert slug_month("09_2026") == "2026-09" and slug_month("0399") == "1999-03"


def test_entry_row():
    e = {"block": "Del Signore v. Nokia , ARB No. 2020-0052, ALJ No. 2019-CFP-00001 (ARB Oct. 21, 2020) "
                  "(Order of Dismissal) PDF", "alj": {"2019-CFP-00001"}}
    r = match.entry_row(e)
    assert (r["case_name"], r["decision_date"], r["decision_title"], r["arb_numbers"]) == \
        ("Del Signore v. Nokia", "2020-10-21", "Order of Dismissal", "2020-0052")


def test_refresh_merge_keeps_old_rows_and_adds_new():
    old = pd.DataFrame({"decision_id": ["A", "B"], "x": [1, 2]})
    new = pd.DataFrame({"decision_id": ["B", "C"], "x": [20, 3]})
    m = refresh.merge(old, new)
    assert sorted(m["decision_id"]) == ["A", "B", "C"]
    assert m.set_index("decision_id").loc["B", "x"] == 20


def _unlinked_row(line, parties="A v. B"):
    return {"doc_urls": [], "listing_line": line, "parties": parties}


def test_unlinked_ids_are_stable_when_other_rows_are_added():
    import build
    a, b = "Order (ARB Jan. 30, 1997)", "Order Denying Relief (ARB Aug. 19, 2019)"
    first = {}
    ids1 = [build.decision_id(_unlinked_row(x), first) for x in (a, b)]
    second = {}
    ids2 = [build.decision_id(_unlinked_row(x), second) for x in ("A new order (ARB Dec. 1, 2026)", a, b)]
    assert ids1 == ids2[1:] and ids1[0] != ids1[1] and ids1[0].startswith("UNLINKED-")
    assert build.decision_id(_unlinked_row(a), {}) == ids1[0]


def test_identical_unlinked_lines_get_a_suffix_not_a_collision():
    import build
    seen = {}
    one, two = (build.decision_id(_unlinked_row("Order"), seen) for _ in range(2))
    assert two == one + "-2"


def test_positional_unlinked_rows_are_replaced_by_hash_ids():
    old = pd.DataFrame({"decision_id": ["UNLINKED-001", "UNLINKED-002", "A/1.PDF"],
                        "listing_line": ["Order one", "Order gone", "x"]})
    new = pd.DataFrame({"decision_id": ["UNLINKED-AAAAAAAAAA", "A/1.PDF"], "listing_line": ["Order one", "x"]})
    kept, n = refresh.drop_positional_unlinked(old, new)
    assert n == 1 and sorted(kept["decision_id"]) == ["A/1.PDF", "UNLINKED-002"]


def test_retryable_statuses_and_transient_failures():
    for s in ("HTTP 500", "HTTP 404", "error: ReadTimeout", "pdftotext error"):
        assert refresh.retryable(s)
    for s in ("ok", "no text layer", "not fetched: robots.txt disallows", None, float("nan")):
        assert not refresh.retryable(s)
    assert refresh.transient_failures(["ok", "HTTP 404", "HTTP 503", "HTTP 403", "error: X", "pdftotext error"]) == 4


def test_newest_age():
    from datetime import date
    assert refresh.newest_age([None, date(2026, 10, 26), date(2025, 1, 1)], date(2026, 12, 5))[1] == 40


def test_attach_text_retries_failed_fetches_with_a_cap(monkeypatch):
    import text as textmod
    calls = []
    monkeypatch.setattr(textmod, "allowed", lambda u: True)
    monkeypatch.setattr(textmod, "extract", lambda u, s: calls.append(u) or {"text": "x" * 300, "pages": 2, "text_status": "ok"})
    monkeypatch.setattr(refresh.time, "sleep", lambda s: None)
    monkeypatch.setattr(refresh, "MAX_RETRY", 1)
    old = pd.DataFrame({"url": ["u1", "u2", "u3"], "text": [None, "t", None], "text_chars": [0, 1, 0], "pages": [None, 1, None],
                        "text_status": ["HTTP 503", "ok", "error: ReadTimeout"]})
    df, got, again = refresh.attach_text(pd.DataFrame({"url": ["u1", "u2", "u3", "u4"]}), old)
    assert again == {"u1"} and sorted(calls) == ["u1", "u4"]
    assert df.set_index("url").loc["u3", "text_status"] == "error: ReadTimeout"  # past the cap, still failed
    assert df.set_index("url").loc["u1", "text_status"] == "ok"


def test_refresh_stops_without_hf_token(monkeypatch):
    import pytest
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.setattr(sys, "argv", ["refresh.py"])
    with pytest.raises(SystemExit) as e:
        refresh.main()
    assert "HF_TOKEN is not set" in str(e.value)


def test_merge_listing_lets_the_fresh_build_win_and_keeps_column_order():
    old_full = pd.DataFrame({"decision_id": ["A", "B"], "decision_date": ["2020-01-01", "2020-02-02"],
                             "text": ["old a", "old b"]})
    new = pd.DataFrame({"decision_id": ["B", "C"], "text": ["new b", "new c"],
                        "decision_date": ["2021-02-02", "2021-03-03"]})
    m = refresh.merge_listing(old_full, new).set_index("decision_id")
    assert list(m.index) == ["B", "C", "A"] or sorted(m.index) == ["A", "B", "C"]
    assert m.loc["B", "decision_date"] == "2021-02-02" and m.loc["A", "decision_date"] == "2020-01-01"
    assert list(refresh.merge_listing(old_full, new).columns) == ["decision_id", "decision_date", "text"]
    # the old call order (merge(new, old_full)) kept the stale value: this is what the fix replaced
    assert refresh.merge(new, old_full).set_index("decision_id").loc["B", "decision_date"] == "2020-02-02"
