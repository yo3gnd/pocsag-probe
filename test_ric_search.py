#!/usr/bin/env python3

import re

from pocsag_probe import expand_ric_search, MAX_RIC, render_message_template


def xs(p):
    return list(expand_ric_search(p))


def ck(p, n, a, b):
    rs = xs(p)
    assert len(rs) == n, (p, len(rs), n)
    assert rs[0] == a, (p, rs[0], a)
    assert rs[-1] == b, (p, rs[-1], b)


def same(a, b):
    ra = xs(a)
    rb = xs(b)
    assert ra == rb, (a, b, len(ra), len(rb))


def all7(p):
    rs = xs(p)
    assert rs
    assert all(0 <= r <= MAX_RIC for r in rs), p
    assert rs == sorted(rs), p
    assert len(rs) == len(set(rs)), p


def bad(p):
    try:
        xs(p)
    except ValueError:
        return
    raise AssertionError(p)


def t_suffix():
    ck("7152", 209, 7152, 2087152)
    ck("*7152", 209, 7152, 2087152)
    same("7152", "*7152")

    ck("1234", 210, 1234, 2091234)
    ck("xxx1234", 210, 1234, 2091234)
    ck("???1234", 210, 1234, 2091234)
    same("xxx1234", "???1234")


def t_star():
    ck("1*23", 10000, 1000023, 1999923)
    ck("1*2?", 100000, 1000020, 1999929)
    ck("*", MAX_RIC + 1, 0, MAX_RIC)
    ck("*000000", 3, 0, 2000000)


def t_clip_top():
    ck("209715?", 2, 2097150, 2097151)
    ck("2097???", 152, 2097000, 2097151)
    ck("x097152", 2, 97152, 1097152)


def t_exact():
    ck("2097151", 1, 2097151, 2097151)


def t_long_suffix():
    ck("320118", 2, 320118, 1320118)
    ck("3201x8", 20, 320108, 1320198)
    same("3201x8", "*3201?8")


def t_bad():
    bad("2097152")
    bad("9xxxxxx")
    bad("21*")
    bad("*******")
    bad("1*2*3")
    bad("12?34*5")
    bad("12a34")
    bad("")
    bad("........")


def t_shape():
    for p in ["7152", "*7152", "xxx1234", "1*23", "1*2?", "2097???", "x097152", "3201x8", "*"]:
        all7(p)


def t_tpl():
    s = render_message_template("_dt_ _date_ _tm_ _tm_utc_ _time_ _time_utc_ _timeext_ _freq_ _ric_", 153850000, 118)
    assert re.search(r"\b\d{4}-\d{2}-\d{2}\b", s), s
    assert re.search(r"\b[A-Z][a-z]{2}, \d{2} [A-Z][a-z]{2} \d{4}\b", s), s
    assert len(re.findall(r"\b\d{6}\b", s)) >= 2, s
    assert len(re.findall(r"\b\d{2}:\d{2}\b", s)) >= 2, s
    assert re.search(r"\b\d{2}:\d{2}:\d{2}\b", s), s
    assert "153.850" in s, s
    assert "0000118" in s, s


def main():
    t_suffix()
    t_star()
    t_clip_top()
    t_exact()
    t_long_suffix()
    t_bad()
    t_shape()
    t_tpl()
    print("ok")


if __name__ == "__main__":
    main()
