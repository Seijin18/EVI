"""A marca da EVI: o contorno do busto (orelhas, topete, queixo e gola), num quadro 64 x 64.

O mesmo traço serve à página (SVG em linha) e à bandeja (desenhado com o Pillow).
Traçado a partir de uma imagem de referência da Eevee; uso pessoal.
"""

from __future__ import annotations

from markupsafe import Markup
from PIL import Image, ImageDraw

CONTORNO = (
    "M5.4 2 L11.6 7.5 L16.7 13.1 L19.5 18.3 L21.4 23.5 L21.9 23.4 L22.3 22.8 L22.3 21.9 L23 21.4 "
    "L23 20.4 L24.3 20.8 L24.8 20.4 L24.5 18.8 L27.3 19.6 L27.6 18.9 L29.1 18.8 L29.3 17.4 L29.6 17.2 "
    "L31.7 18.5 L32.3 18.5 L34.4 17.2 L34.7 17.4 L34.9 18.8 L36.4 18.9 L36.7 19.6 L39.5 18.8 L39.2 20.4 "
    "L39.7 20.8 L41 20.4 L41 21.4 L41.7 21.9 L41.7 22.8 L42.1 23.4 L42.6 23.5 L45.7 15.8 L48.5 11.6 "
    "L55.4 4.6 L58.2 2.2 L58.8 2.1 L59 5.4 L58.4 10.2 L57.5 13.4 L55.4 18.3 L52.8 21.9 L50.1 24.4 "
    "L45.1 28.1 L45.2 33.2 L43.9 39.7 L43.9 42.9 L45.8 44.5 L48.3 49 L47 49.4 L48 53.2 L47.6 56.1 "
    "L47.3 56.4 L46.9 55.2 L46.5 55.1 L45.1 58.4 L44.9 56.7 L44.4 56.4 L42.3 59 L39.3 61 L38.7 62 "
    "L25.3 62 L24.7 61 L21.7 59 L19.6 56.4 L19.1 56.7 L18.9 58.4 L17.5 55.1 L17.1 55.2 L16.6 56.4 "
    "L16.2 55.5 L16 53.2 L17 49.4 L15.7 49 L18.2 44.5 L20.2 42.6 L20.2 39.8 L18.8 33.2 L18.9 28.1 "
    "L13.9 24.4 L11.2 21.9 L8.6 18.3 L6.5 13.4 L5.3 8.7 L5 3 Z"
)
QUEIXO = (
    "M18.2 44.5 L20.1 44.5 L21.3 44.9 L24.2 47.7 L25.1 47.3 L29.5 48.4 L36.5 48.2 L38.9 47.3 "
    "L39.8 47.7 L42.7 44.9 L43.9 44.5 L45.8 44.5"
)

# Cor de cada estado da bandeja: o elemento de uma evolução (tons para fundo escuro).
CORES_ESTADO = {
    "verde": (79, 191, 139),      # folha: ok
    "amarelo": (245, 213, 71),    # raio: degradada
    "vermelho": (240, 100, 60),   # fogo: fora
    "jogo": (180, 140, 255),      # psíquico: modo jogo
    "andamento": (79, 168, 240),  # água: ação em andamento
}


def pontos(d: str) -> list[tuple[float, float]]:
    """Pontos de um caminho feito só de M/L (e Z no fim)."""
    out = []
    for parte in d.replace("M", "").replace("Z", "").split("L"):
        x, y = parte.split()
        out.append((float(x), float(y)))
    return out


def svg(classe: str = "", rotulo: str = "EVI") -> Markup:
    """SVG em linha; a cor e a espessura vêm do CSS (a CSP não deixa estilo em linha)."""
    return Markup(
        '<svg class="marca {c}" viewBox="0 0 64 64" role="img" aria-label="{r}">'
        '<path class="contorno" d="{d1}"></path><path class="queixo" d="{d2}"></path></svg>'
    ).format(c=classe, r=rotulo, d1=CONTORNO, d2=QUEIXO)


def desenhar(cor: tuple[int, int, int], tamanho: int = 64, queixo: bool = True) -> Image.Image:
    """Contorno na cor dada, com um halo escuro para aparecer em barra clara e escura."""
    k = 4  # desenha em 4x e reduz: bordas suaves
    lado = tamanho * k
    esc = lado / 64.0
    img = Image.new("RGBA", (lado, lado), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    traco = max(2, int(round(lado * 0.085)))
    linhas = [pontos(CONTORNO)]
    if queixo:
        linhas.append(pontos(QUEIXO))
    for i, pts in enumerate(linhas):
        xy = [(x * esc, y * esc) for x, y in pts] + ([(pts[0][0] * esc, pts[0][1] * esc)] if i == 0 else [])
        d.line(xy, fill=(0, 0, 0, 150), width=traco + int(lado * 0.05), joint="curve")
    for i, pts in enumerate(linhas):
        xy = [(x * esc, y * esc) for x, y in pts] + ([(pts[0][0] * esc, pts[0][1] * esc)] if i == 0 else [])
        d.line(xy, fill=cor + (255,), width=traco if i == 0 else max(2, int(traco * 0.8)), joint="curve")
    return img.resize((tamanho, tamanho), Image.LANCZOS)
