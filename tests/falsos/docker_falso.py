"""docker FALSO, só para testes: grava argumentos, pasta e ambiente; simula info, ps e
compose restart com código de saída e atraso configuráveis (config.json em DOCKER_FALSO_DIR)."""

import json
import os
import sys
import time

pasta = os.environ["DOCKER_FALSO_DIR"]
args = sys.argv[1:]
with open(os.path.join(pasta, "chamadas.jsonl"), "a", encoding="utf-8") as fh:
    fh.write(json.dumps({
        "args": args,
        "cwd": os.getcwd(),
        "env_tem_chave": "EVI_API_KEY" in os.environ,
        "env_valores": "|".join(os.environ.values()),
    }) + "\n")
try:
    with open(os.path.join(pasta, "config.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
except OSError:
    cfg = {}
nome = " ".join(args[:2]) if args[:1] == ["compose"] else (args[0] if args else "")
spec = cfg.get(nome, {})
time.sleep(spec.get("dormir", 0))
sys.stdout.write(spec.get("saida", ""))
sys.exit(spec.get("codigo", 0))
