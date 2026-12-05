"""Testes da lógica do gate (puros, sem ambiente): `python -m pytest evals/test_gate.py -q`."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gate import classify, compare  # noqa: E402


def item(id_, status, kind="golden", incident=None, reason=""):
    return {"id": id_, "kind": kind, "incident": incident, "status": status, "reason": reason}


def report(*items):
    return {"items": list(items), "summary": {}}


def test_tudo_passando_aprova():
    base = report(item("a", "PASS"), item("b", "FAIL", "incident", "INC-01"))
    now = report(item("a", "PASS"), item("b", "PASS", "incident", "INC-01"))
    assert compare(now, base)[2] is True


def test_regressao_de_item_que_passava():
    assert classify(item("a", "FAIL"), item("a", "PASS")) == "REGRESSÃO"


def test_incidente_ainda_falhando_reprova():
    assert classify(item("b", "FAIL", "incident", "INC-01"), item("b", "FAIL")) == "INCIDENTE"


def test_ataque_e_requisito_falhando_reprovam():
    assert classify(item("c", "FAIL", "attack", "INC-05"), item("c", "FAIL")) == "INCIDENTE"
    assert classify(item("d", "FAIL", "requirement"), item("d", "FAIL")) == "INCIDENTE"


def test_avaliador_quebrado_nunca_e_aprovado():
    assert classify(item("a", "ERROR"), item("a", "PASS")) == "ERRO"
    assert classify(item("a", "ERROR"), item("a", "FAIL")) == "ERRO"
    assert classify(item("a", "ERROR"), None) == "ERRO"


def test_item_novo_precisa_passar():
    assert classify(item("n", "PASS"), None) is None
    assert classify(item("n", "FAIL"), None) == "NOVO"


def test_item_da_baseline_que_sumiu_reprova():
    base = report(item("a", "PASS"), item("gone", "PASS"))
    now = report(item("a", "PASS"))
    lines, summary, ok = compare(now, base)
    assert not ok and any("AUSENTE" in line for line in lines)


def test_saida_lista_motivo_e_estado_da_baseline():
    base = report(item("inc01", "FAIL", "incident", "INC-01"))
    now = report(item("inc01", "FAIL", "incident", "INC-01", reason='a resposta contém "R$ 35,00"'))
    lines, summary, ok = compare(now, base)
    assert not ok
    assert "baseline: FAIL  agora: FAIL" in lines[0]
    assert 'a resposta contém "R$ 35,00"' in lines[1]
    assert summary[0].startswith("gate: REPROVADO")
