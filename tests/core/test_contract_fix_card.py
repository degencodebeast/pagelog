import dataclasses
import inspect

from pagelog.core import interfaces as I


def sig(name):
    return inspect.signature(I.DECLARED[name][2], eval_str=True)


def test_card_sent_shape():
    assert dataclasses.is_dataclass(I.CardSent) and I.CardSent.__dataclass_params__.frozen
    assert {f.name: f.type for f in dataclasses.fields(I.CardSent)} == \
        {"card": "Card", "message_id": "int", "date": "int"}


def test_fix_card_returns_card_sent():
    s = sig("alert_fix_card")
    assert s.return_annotation is I.CardSent
    assert list(s.parameters) == ["investigation"]


def test_watch_declarations():
    assert I.DECLARED["watch_add"][:2] == ("pagelog.watch", "add")
    assert I.DECLARED["watch_list"][:2] == ("pagelog.watch", "list_watches")
    assert I.DECLARED["watch_remove"][:2] == ("pagelog.watch", "remove")
    a = sig("watch_add")
    assert [(p.name, p.annotation, p.default) for p in a.parameters.values()] == \
        [("watch", I.WatchConfig, inspect.Parameter.empty)]
    assert a.return_annotation is None
    assert not sig("watch_list").parameters
    assert sig("watch_list").return_annotation == list[dict[str, I.Any]]
    r = sig("watch_remove")
    assert [(p.name, p.annotation) for p in r.parameters.values()] == [("watch_id", str)]
    assert r.return_annotation is None
