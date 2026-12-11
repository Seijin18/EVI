"""A marca da EVI: o contorno da cabeça (orelhas, topete e queixo), num quadro 64 x 64.

O mesmo traço serve à página (SVG em linha) e à bandeja (desenhado com o Pillow).
"""

from __future__ import annotations

from markupsafe import Markup
from PIL import Image, ImageDraw

CONTORNO = (
    "M5.4 8.8 L11.6 14.3 L16.7 19.9 L19.5 25.1 L21.4 30.3 L21.9 30.2 L22.3 29.6 L22.3 28.7 L23 28.2 "
    "L23 27.2 L24.3 27.6 L24.8 27.2 L24.5 25.6 L27.3 26.4 L27.6 25.7 L29.1 25.6 L29.3 24.2 L29.6 24 "
    "L31.7 25.3 L32.3 25.3 L34.4 24 L34.7 24.2 L34.9 25.6 L36.4 25.7 L36.7 26.4 L39.5 25.6 "
    "L39.2 27.2 L39.7 27.6 L41 27.2 L41 28.2 L41.7 28.7 L41.7 29.6 L42.1 30.2 L42.6 30.3 L45.7 22.6 "
    "L48.5 18.4 L55.4 11.4 L58.2 9 L58.8 8.9 L59 12.2 L58.4 17 L57.5 20.2 L55.4 25.1 L52.8 28.7 "
    "L50.1 31.2 L45.1 34.9 L45.2 40 L43.9 46.5 L43.6 50.4 L41.8 53.1 L38.8 55 L32 55.8 L25.2 55 "
    "L22.2 53.1 L20.4 50.4 L20.2 46.6 L18.8 40 L18.9 34.9 L13.9 31.2 L11.2 28.7 L8.6 25.1 L6.5 20.2 "
    "L5.3 15.5 L5 9.8 Z"
)

# Cor de cada estado da bandeja, nomeada por um elemento (tons para fundo escuro).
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
        '<path class="contorno" d="{d}"></path></svg>'
    ).format(c=classe, r=rotulo, d=CONTORNO)


def _tracar(d: ImageDraw.ImageDraw, esc: float, cor: tuple, largura: int) -> None:
    pts = [(x * esc, y * esc) for x, y in pontos(CONTORNO)]
    d.line(pts + [pts[0]], fill=cor, width=largura, joint="curve")


def desenhar(cor: tuple[int, int, int], tamanho: int = 64) -> Image.Image:
    """Contorno na cor dada, com um halo escuro para aparecer em barra clara e escura."""
    k = 4  # desenha em 4x e reduz: bordas suaves
    lado = tamanho * k
    img = Image.new("RGBA", (lado, lado), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    traco = max(2, int(round(lado * 0.085)))
    _tracar(d, lado / 64.0, (0, 0, 0, 150), traco + int(lado * 0.05))
    _tracar(d, lado / 64.0, cor + (255,), traco)
    return img.resize((tamanho, tamanho), Image.LANCZOS)


# Ícone da janela e da barra de tarefas: o mesmo do topo da página (caixa de 52 px com aro de 2 px
# na cor de destaque e a cabeça em 30 px no centro), num disco grafite.
COR_APP = (242, 193, 78)
FUNDO_APP = (14, 16, 20)
TAMANHOS_ICO = (16, 20, 24, 32, 40, 48, 64, 128, 256)
CAIXA_TOPO, ARO_TOPO, MARCA_TOPO = 52, 2, 30  # px, como no painel.css (tema Lua)


def desenhar_app(tamanho: int) -> Image.Image:
    k = 4
    lado = tamanho * k
    img = Image.new("RGBA", (lado, lado), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    minimo = 1.1 * k  # nenhum traço abaixo de ~1 px no tamanho final (16 px continua legível)
    aro = max(lado * ARO_TOPO / CAIXA_TOPO, minimo)
    d.ellipse((0, 0, lado - 1, lado - 1), fill=COR_APP + (255,))
    d.ellipse((aro, aro, lado - 1 - aro, lado - 1 - aro), fill=FUNDO_APP + (255,))
    esc = lado * MARCA_TOPO / CAIXA_TOPO / 64.0
    traco = max(4 * esc, minimo)  # stroke-width 4 no viewBox, como no SVG
    pts = [(lado / 2 + (x - 32) * esc, lado / 2 + (y - 32) * esc) for x, y in pontos(CONTORNO)]
    d.line(pts + [pts[0]], fill=COR_APP + (255,), width=int(round(traco)), joint="curve")
    return img.resize((tamanho, tamanho), Image.LANCZOS)


def salvar_ico(caminho) -> None:
    """Grava um .ico com cada tamanho desenhado à parte (nítido também em 16 px)."""
    imagens = [desenhar_app(t) for t in TAMANHOS_ICO]
    imagens[-1].save(caminho, format="ICO", sizes=[(t, t) for t in TAMANHOS_ICO],
                     append_images=imagens[:-1])
