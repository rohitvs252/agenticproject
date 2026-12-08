"""Quick terminal chat:  python -m text2sql.cli"""
import logging

from . import agent, config


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("text2sql.cli").info("Using Gemini model %s", config.LLM_MODEL)
    history = []
    print("University Intelligence Agent. Ctrl-C at the prompt to quit.")
    while True:
        try:
            q = input("\n> ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            return
        if not q:
            continue
        try:
            r = agent.run(q, history)
        except KeyboardInterrupt:
            print("\n(cancelled)")
            continue
        except Exception as e:
            print(f"\nError: {type(e).__name__}: {e}")
            continue
        for e in r.evidence:
            mark = "ok " if e["ok"] else "ERR"
            print(f"  [{mark}] {e['purpose']}\n        {e['sql']}")
            if not e["ok"]:
                print(f"        -> {e.get('error')}")
        print(f"\n{r.answer}\n  ({r.tool_calls} tool calls)")
        history += [{"role": "user", "content": q}, {"role": "assistant", "content": r.answer}]


if __name__ == "__main__":
    main()