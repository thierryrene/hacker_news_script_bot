"""Executa o piloto em estado independente e publica um relatório para leitura."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import time
from zoneinfo import ZoneInfo

from radar_collect import RadarBusyError, RadarStore, collect
from radar_analysis import analyze
from dashboard_radar_changes import append_version

BRASILIA = ZoneInfo("America/Sao_Paulo")
WINDOW_SECONDS = 90 * 86400
MAX_LLM_CALLS = 3


def atomic_json(path, obj, mode=0o640):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(obj, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
            os.chmod(temporary, mode)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def read_json(path, fallback):
    try:
        with path.open(encoding="utf-8") as stream:
            return json.load(stream)
    except FileNotFoundError:
        return fallback


def llm_callback(state, day):
    """No máximo um lote diário, com orçamento explícito de chamadas."""
    budget_path = state / "llm-budget.json"
    if read_json(budget_path, {}).get("day") == day or not os.environ.get("GEMINI_API_KEY"):
        return None
    left = MAX_LLM_CALLS

    def generate(prompt, schema):
        nonlocal left
        if not left:
            raise RuntimeError("Orçamento diário do Radar esgotado.")
        left -= 1
        atomic_json(budget_path, {"day": day, "calls": MAX_LLM_CALLS - left})
        from llm import call_llm_json

        return call_llm_json(
            prompt, schema, retries=1, provider="gemini",
            model=os.environ.get("HN_RADAR_MODEL", "gemini-2.5-flash"),
        )
    return generate


def publish_report(store, state, out, now):
    previous = read_json(out, {})
    reviews = read_json(state / "reviews.json", [])
    by_id = {review["signal_id"]: review for review in reviews}
    for signal in previous.get("signals", []):
        if signal["id"] in by_id:
            signal["review"] = by_id[signal["id"]]
    today = datetime.fromtimestamp(now, BRASILIA)
    generate = llm_callback(state, today.date().isoformat()) if today.hour >= 10 else None
    collected = collect(store, now=now)
    history = store.history(now - WINDOW_SECONDS, now)
    report = analyze(history, now=now, generate=generate, previous=previous)
    report["coverage"] = store.coverage(now - WINDOW_SECONDS, now)
    report["observations"] = len(history)
    report["collection_status"] = collected["status"]
    report["versions"] = append_version(previous.get("versions", []), report)
    atomic_json(out, report)
    print(json.dumps({
        "collection": collected["status"], "observations": len(history),
        "signals": len(report["signals"]), "weekly": len(report.get("weekly", [])),
    }))


def record_review(state, out, args, now):
    current = read_json(out, {})
    signal = next((s for s in current.get("signals", []) if s["id"] == args.signal), None)
    if not signal:
        raise ValueError("Sinal não encontrado no último relatório.")
    allowed = {s["id"] for s in signal["sources"]}
    if not set(args.source).issubset(allowed):
        raise ValueError("Use os IDs das fontes exibidas no sinal.")
    reason = args.reason.strip()
    if not reason or len(reason) > 1000:
        raise ValueError("Escreva uma justificativa com até 1.000 caracteres.")
    reviews = read_json(state / "reviews.json", [])
    reviews.append({"signal_id": args.signal, "status": args.status,
                    "reason": reason, "source_ids": list(dict.fromkeys(args.source)), "at": now})
    atomic_json(state / "reviews.json", reviews)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("collect")
    review = subparsers.add_parser("review")
    review.add_argument("signal")
    review.add_argument("status", choices=("confirmed", "weakened"))
    review.add_argument("--reason", required=True)
    review.add_argument("--source", type=int, action="append", required=True)
    args = parser.parse_args()
    now = int(time.time())
    local = datetime.fromtimestamp(now, BRASILIA)
    if args.action == "collect" and 7 <= local.hour < 10:
        print("Coleta adiada durante a janela reservada ao digest.")
        return
    try:
        store = RadarStore(args.state / "radar.db")
        with store.lock():
            if args.action == "collect":
                publish_report(store, args.state, args.output, now)
            else:
                record_review(args.state, args.output, args, now)
    except RadarBusyError:
        print("O Radar já está em execução.")


if __name__ == "__main__":
    main()
