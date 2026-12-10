"""
regre_visual_tn_core.py
========================
Lógica PURA de comparación estructural/visual para la herramienta de
regresión visual de TN. No depende de Selenium: solo de cv2/numpy/PIL
(para el diff visual) y de la librería estándar. Se separa así para poder
testear toda la lógica de detección de falsos positivos sin necesitar un
navegador ni acceso de red.

El script que orquesta Selenium (regre_visual_tn.py) importa este módulo.
"""

import re
import math
from collections import defaultdict

# =====================================================================
# CONFIGURACIÓN DE TOLERANCIAS Y MASKING
# =====================================================================

# Antes: 0px (cualquier subpíxel de antialiasing/redondeo contaba como falla).
# Ahora: tolerancia real. Configurable por llamada, este es el default.
UMBRAL_PIXELES_TOLERANCIA_DEFAULT = 3

# Tamaño mínimo de un cluster de "desplazamiento en cascada" para
# colapsarlo en un solo hallazgo de causa raíz en vez de N hallazgos sueltos.
CASCADE_MIN_SIZE = 3

# Tolerancia (en px) para considerar que dos elementos comparten el mismo
# delta de Y dentro de un cluster de cascada.
CASCADE_Y_EPSILON = 2

# Diferencia visual (0-1, fracción de píxeles distintos normalizada) por
# debajo de la cual, aunque el DOM haya detectado una diferencia de
# posición/tamaño, se considera que no hay impacto visual real.
UMBRAL_DIFERENCIA_VISUAL = 0.03

# Patrones (substring, case-insensitive) de id/clase que identifican
# contenedores de ads o contenido de terceros no determinístico. Estos
# elementos se EXCLUYEN de la comparación DOM (no solo se ocultan para
# limpiar popups, como hacían los scripts originales).
PATRONES_EXCLUSION = [
    # Renderer interno del ad (el iframe/div donde el SDK de Google/DFP
    # pinta la creatividad) — no tiene sentido comparar SU geometría propia,
    # ya la cubre (con contenido ignorado) el contenedor/slot que lo envuelve,
    # ver PATRONES_AD_SLOT_CONTENEDOR más abajo.
    'google_ads_iframe', 'dfp-ad', 'aniBox',
    'teads', 'outbrain', 'taboola', 'criteo', 'moat', 'doubleclick',
    'recommend', 'recomendad', 'widget-clima', 'widget-dolar',
    'cotizacion', 'contador-en-vivo', 'live-counter',
    # Bitmovin Player UI (reproductor de video, usado en "Vivo"/streaming):
    # sus controles (play/pause, seek bar, tiempo, subtítulos) se redibujan
    # con tamaños/posiciones distintos según el estado de reproducción
    # (buffering, si está pausado, tiempo transcurrido) en el momento exacto
    # de la captura — no es un cambio del sitio. Visto en v721/mobile: el
    # 100% de las 138 "fallas graves" de Vivo eran elementos bmpui-id-*.
    'bmpui',
    # OneSignal: banner/slidedown pidiendo permiso de notificaciones push.
    # Aparece o no (y en distinto momento) según si el navegador/perfil ya
    # respondió el permiso antes, no según cambios del sitio. Visto en
    # Homepage v719 desktop: causaba una cascada de 12 elementos corridos
    # en Y (todo lo de abajo empujado por el alto del banner).
    'onesignal',
]

# Contenedores/slots de ads: a diferencia de PATRONES_EXCLUSION, estos NO se
# excluyen de la comparación — el usuario pidió explícitamente poder detectar
# si el DIV que reserva el espacio del ad cambia de tamaño/posición de forma
# no explicada por la rotación normal de creatividades (un bug real de
# integración), en vez de ignorar los ads por completo. Siguen tratándose
# como "identidad débil" (sin texto/id propio) y su contenido interno se
# sigue ignorando vía la señal de iframe_src en _contenido_distinto: si el
# iframe de adentro cambió de src/id (rotó de creativo, lo normal en
# cualquier corrida), NO se reporta nada; si el contenedor cambia de tamaño
# con el MISMO iframe adentro (o sin ninguna señal legible), sí se compara
# como cualquier otro elemento.
PATRONES_AD_SLOT_CONTENEDOR = [
    'ad-slot', 'parent-ad-slot', 'ad-slot-header', 'ad-slot-caja',
    'ad-slot-megalateral', 'banner-container', 'cont-sidebar-ad',
]

_PATRONES_EXCLUSION_RE = re.compile(
    '|'.join(re.escape(p) for p in PATRONES_EXCLUSION), re.IGNORECASE
)

# Spinners / loaders / skeletons: indicadores de carga que aparecen o no
# según en qué momento exacto se sacó la captura, no según la versión.
# Se matchea por PALABRA dentro de cada clase/id (separada por - o _), no
# por substring, para no excluir por error clases como "downloads" o
# "lazyloaded". Ej. que matchean: spinner, notifications-loader,
# btn2-loading-icon, isLoading, card-skeleton.
_SPINNER_TOKEN_RE = re.compile(
    r'(^|[-_])(spinner|spin|loader|loading|isloading|skeleton|shimmer)([-_]|$)', re.IGNORECASE
)


TAMANIO_MAX_SPINNER = 150  # px


def armar_url_version(base_url, version_number):
    """Agrega ?d=VERSION a la URL respetando el #fragmento, que tiene que
    quedar al final (ej. https://tn.com.ar/#megamenu -> https://tn.com.ar/?d=753#megamenu)."""
    url, sep, fragmento = base_url.partition('#')
    url = f"{url}&d={version_number}" if '?' in url else f"{url}?d={version_number}"
    return url + sep + fragmento


def accion_de_url(url, acciones):
    """Devuelve la accion configurada para la URL segun su #fragmento
    (ej. #megamenu), o None si es una URL comun."""
    if not acciones or '#' not in url:
        return None
    return acciones.get(url.split('#', 1)[1])


def elemento_es_spinner(item):
    """True si el elemento es un indicador de carga: por nombre de clase/id
    (ver _SPINNER_TOKEN_RE) o porque tiene una animación CSS infinita
    (todo spinner gira/late en loop) y es chico. La animación la informa el JS de
    extracción en 'anim_infinita' (si no viene, se ignora esa señal)."""
    # Solo elementos chicos: un spinner es un ícono. Así no se excluyen
    # cosas grandes con animación en loop (un ticker, un banner animado),
    # que se siguen comparando como antes.
    if (item.get('anim_infinita')
            and (item.get('width') or 0) <= TAMANIO_MAX_SPINNER
            and (item.get('height') or 0) <= TAMANIO_MAX_SPINNER):
        return True
    tokens = f"{item.get('id_attr') or ''} {item.get('class_attr') or ''}".split()
    return any(_SPINNER_TOKEN_RE.search(t) for t in tokens)


def elemento_fuera_de_pantalla(item):
    """
    True si el elemento está posicionado completamente fuera del área
    visible por el propio sitio — patrón común de accesibilidad/UI para
    ocultar contenido sin sacarlo del DOM (ej. `left:-9999px` en un panel
    de búsqueda o un menú colapsado, siempre con offsets de varios miles
    de píxeles). No tiene sentido comparar geometría/estilo de algo que
    nunca es visible, ni en V1 ni en V2.

    Caso real: El Doce desktop v721, Deportes y Estadísticas deportes —
    un G1 en X/Y ≈ -10000 en ambas versiones, tamaño levemente distinto
    (ej. 41.20px -> 34.41px), bloqueando el veredicto de PROD por un
    elemento que ningún usuario real llega a ver. Pedido explícito del
    usuario: excluir estos casos de la comparación, igual que ya se hace
    con ads/contenido de terceros (PATRONES_EXCLUSION).

    Se usa "completamente afuera" (x+width<0 o y+height<0), no un umbral
    arbitrario de píxeles, para no descartar por error un elemento
    apenas cortado en el borde (ej. x=-2, width=5 sigue siendo
    parcialmente visible).
    """
    x = item.get('x', 0) or 0
    y = item.get('y', 0) or 0
    width = item.get('width', 0) or 0
    height = item.get('height', 0) or 0
    return (x + width) < 0 or (y + height) < 0


def elemento_excluido(item):
    """
    True si el id o clase del elemento matchea algún patrón de masking total
    (contenido de terceros, widgets dinámicos conocidos, o el renderer
    interno de un ad). Los CONTENEDORES de ad-slot (PATRONES_AD_SLOT_CONTENEDOR)
    a propósito NO están acá: esos se comparan (ver comentario arriba).
    """
    if elemento_es_spinner(item):
        return True
    id_attr = (item.get('id_attr') or '')
    class_attr = (item.get('class_attr') or '')
    texto = f"{id_attr} {class_attr}"
    if not texto.strip():
        return False
    return bool(_PATRONES_EXCLUSION_RE.search(texto))


# =====================================================================
# FINGERPRINT DE IDENTIDAD DE ELEMENTO (reemplazo de nth-child puro)
# =====================================================================

# Clases que parecen generadas/hasheadas (CSS-in-JS, hashes de build) y no
# aportan identidad estable: se descartan del fingerprint.
_CLASE_GENERADA_RE = re.compile(r'^[a-z0-9_-]{0,3}[a-f0-9]{6,}$|^css-[a-z0-9]+$', re.IGNORECASE)


def _clases_estables(class_attr):
    if not class_attr:
        return []
    clases = [c for c in class_attr.split() if c]
    estables = [c for c in clases if not _CLASE_GENERADA_RE.match(c)]
    return sorted(estables)  # orden estable, no depende del orden en el DOM


def _id_estable(id_attr):
    """
    Un id real asignado por el sitio (ej: 'player', 'main-nav') es la señal
    de identidad MÁS fuerte que hay — más confiable que clases o texto, que
    pueden cambiar legítimamente sin que el elemento sea "otro" (un
    reproductor de video en vivo, un ad, un ticker). Se descartan los ids
    que parecen generados/hasheados (mismo patrón que las clases generadas).
    """
    id_attr = (id_attr or '').strip()
    if not id_attr or _CLASE_GENERADA_RE.match(id_attr):
        return None
    return id_attr


def construir_fingerprint(item):
    """
    Identidad de un elemento basada en su naturaleza, no en su posición
    entre hermanos. Esto evita que insertar/mover UN elemento rompa la
    identidad de todos los que están después de él (el problema principal
    de nth-child puro).

    Si el elemento tiene un id real (no generado), ES la identidad —
    ignorando texto/clases. Caso real (v719, "Vivo"): div#player quedaba
    AUSENTE V2 + NUEVO EN V2 porque su contenido interno cambia según el
    estado de carga del video en vivo (V1 capturado antes de inicializar,
    V2 después), y antes el fingerprint dependía del texto, que difería.

    Si no hay id útil: fingerprint = tag + clases estables (sin hashes) +
    atributos data-* estables + primeros 40 caracteres del texto propio.
    """
    tag = item.get('tag', '')

    id_attr = _id_estable(item.get('id_attr'))
    if id_attr:
        return f'{tag}#{id_attr}'

    clases = _clases_estables(item.get('class_attr', ''))
    data_attrs = item.get('data_attrs', '') or ''
    texto = (item.get('texto', '') or '')[:40].strip()

    partes = [tag]
    if clases:
        partes.append('.'.join(clases))
    if data_attrs:
        partes.append(data_attrs)
    if texto:
        partes.append(texto)

    return '|'.join(partes) if len(partes) > 1 else None  # tag solo no es identidad útil


def indexar_por_fingerprint(data):
    """
    Agrupa los elementos de una corrida (V1 o V2) por fingerprint, en
    orden de aparición en el DOM. Devuelve dict fingerprint -> [items].
    Los elementos sin fingerprint útil (o excluidos por masking) se separan
    aparte para caer al fallback de selector nth-child.
    """
    grupos = defaultdict(list)
    sin_fingerprint = []
    for item in data:
        if elemento_excluido(item):
            continue
        fp = construir_fingerprint(item)
        if fp:
            grupos[fp].append(item)
        else:
            sin_fingerprint.append(item)
    return grupos, sin_fingerprint


def _identidad_es_debil(item):
    """
    True si la identidad de este item viene solo de tag+clases (sin id real
    ni texto propio) — es decir, si dos elementos distintos con la misma
    clase/tag caerían en el mismo fingerprint sin que su CONTENIDO real se
    haya comparado nunca. Caso real (v719, "Listado"/últimas-noticias): las
    tarjetas de noticia son <article class="card">, con el título en un
    <h2> anidado -> texto propio vacío -> el fingerprint es solo
    "article.card", y la tarjeta N de V1 queda emparejada con la tarjeta N
    de V2 aunque sean noticias completamente distintas (el listado se
    actualiza entre una corrida y otra).
    """
    return not _id_estable(item.get('id_attr')) and not (item.get('texto', '') or '').strip()


def _contenido_distinto(item1, item2):
    """
    True si el CONTENIDO real (no la geometría) de los dos elementos
    emparejados difiere -> son en verdad DOS tarjetas/noticias/creatividades
    distintas, no la misma que cambió de tamaño/posición. Tres señales, la
    primera que tenga dato en ambos lados decide:
      1. Texto del subárbol (título/copete real, no solo el texto propio
         usado en el fingerprint).
      2. Imagen del subárbol (primer <img src> o background-image) — hay
         tarjetas (carruseles de "destacados"/"recomendados") que son casi
         puro imagen, sin texto visible ni siquiera anidado. Caso real
         (Homepage v719): un carrusel reordenó sus tarjetas entre la
         captura de V1 y V2 y, sin esta señal, se reportaban ~10 cambios de
         tamaño/posición GRAVE que en realidad eran la misma tarjeta en
         otro lugar + otra ocupando su lugar viejo.
      3. src/id/name del <iframe> del subárbol — para contenedores de ads
         (ad-slot, banner-container, etc.) cuya creatividad se renderiza en
         un iframe de otro origen: no se puede leer texto/imagen de ADENTRO
         (CORS), pero el iframe siempre cambia de src/id en cada request de
         ad, así que sirve igual para detectar "rotó de creativo" sin ver
         el contenido.
    Si NINGUNA señal tiene dato en ambos lados, no hay forma de decidir y
    se sigue comparando geometría normalmente (más vale un posible falso
    positivo raro que ocultar un cambio real sin ninguna evidencia de que
    el contenido cambió).
    """
    t1 = (item1.get('texto_subtree', '') or '').strip()
    t2 = (item2.get('texto_subtree', '') or '').strip()
    if t1 and t2:
        return t1 != t2

    img1 = (item1.get('img_src', '') or '').strip()
    img2 = (item2.get('img_src', '') or '').strip()
    if img1 and img2:
        return img1 != img2

    ifr1 = (item1.get('iframe_src', '') or '').strip()
    ifr2 = (item2.get('iframe_src', '') or '').strip()
    if ifr1 and ifr2:
        return ifr1 != ifr2

    return False


def emparejar_elementos(data_v1, data_v2):
    """
    Empareja elementos de V1 con V2 usando:
      1. Fingerprint + índice de ocurrencia dentro del mismo fingerprint
         (robusto a que se inserte/mueva un hermano no relacionado).
      2. Fallback: selector nth-child clásico, para elementos sin
         fingerprint útil (p. ej. <div> genérico sin clases ni texto).

    Devuelve: (pares, solo_v1, solo_v2)
      pares: lista de (item_v1, item_v2, identidad_debil) — identidad_debil
        es True cuando el emparejamiento se hizo sin ninguna señal de
        contenido (ni id real, ni texto propio, ni siquiera fingerprint:
        cayó al fallback nth-child), es decir, cuando dos elementos
        "distintos" pueden haber quedado apareados solo por ocupar la
        misma posición.
      solo_v1: items de V1 sin matcheo en V2 -> candidatos a AUSENTE V2
      solo_v2: items de V2 sin matcheo en V1 -> candidatos a NUEVO EN V2
    """
    grupos_v1, resto_v1 = indexar_por_fingerprint(data_v1)
    grupos_v2, resto_v2 = indexar_por_fingerprint(data_v2)

    pares = []
    solo_v1 = []
    solo_v2 = []

    fingerprints = set(grupos_v1.keys()) | set(grupos_v2.keys())
    for fp in fingerprints:
        lista_v1 = grupos_v1.get(fp, [])
        lista_v2 = grupos_v2.get(fp, [])
        n = min(len(lista_v1), len(lista_v2))
        for i in range(n):
            debil = _identidad_es_debil(lista_v1[i])
            pares.append((lista_v1[i], lista_v2[i], debil))
        if len(lista_v1) > n:
            solo_v1.extend(lista_v1[n:])
        if len(lista_v2) > n:
            solo_v2.extend(lista_v2[n:])

    # Fallback nth-child para elementos sin fingerprint útil: nunca hubo
    # ninguna señal de contenido en el emparejamiento -> siempre "débil".
    map_v2_selector = {}
    for item in resto_v2:
        map_v2_selector.setdefault(item.get('selector'), []).append(item)

    usados_v2 = set()
    for item1 in resto_v1:
        sel = item1.get('selector')
        candidatos = map_v2_selector.get(sel, [])
        candidato = next((c for c in candidatos if id(c) not in usados_v2), None)
        if candidato is not None:
            usados_v2.add(id(candidato))
            pares.append((item1, candidato, True))
        else:
            solo_v1.append(item1)

    # Fallback por lugar: un elemento sin fingerprint (sin id, clase ni texto
    # propio) cuyo selector cambió solo porque arriba en la página se agregó
    # o sacó un contenedor (ej. div#fusion-app > div:nth-child(6) pasa a ser
    # div:nth-child(7)). Si en V2 hay uno del mismo tag, exactamente en el
    # mismo lugar, con el mismo tamaño y el mismo texto adentro, es el mismo
    # elemento. Caso real (v753, TN Homepage mobile): el firmante «Eduardo
    # Lazzari» (<h3> sin clase, con el nombre en un hijo) salía como «falta»
    # y «aparece» a la vez, GRAVE, en el mismo lugar de la captura.
    def _clave_lugar(it):
        return (it.get('tag'), round(it.get('x', 0)), round(it.get('y', 0)),
                round(it.get('width', 0)), round(it.get('height', 0)),
                (it.get('texto_subtree') or '').strip())

    por_lugar_v2 = defaultdict(list)
    for item in resto_v2:
        if id(item) not in usados_v2:
            por_lugar_v2[_clave_lugar(item)].append(item)
    sin_pareja_v1 = []
    ids_solo_v1 = {id(it) for it in solo_v1}
    for item1 in [it for it in resto_v1 if id(it) in ids_solo_v1]:
        candidatos = por_lugar_v2.get(_clave_lugar(item1), [])
        candidato = next((c for c in candidatos if id(c) not in usados_v2), None)
        if candidato is not None:
            usados_v2.add(id(candidato))
            pares.append((item1, candidato, True))
        else:
            sin_pareja_v1.append(item1)
    ids_resto_v1 = {id(it) for it in resto_v1}
    solo_v1 = [it for it in solo_v1 if id(it) not in ids_resto_v1] + sin_pareja_v1

    for item in resto_v2:
        if id(item) not in usados_v2:
            solo_v2.append(item)

    # Última pasada: "mismo lugar, contenido distinto" para lo que ni el
    # fingerprint ni el fallback nth-child lograron emparejar. Pasa cuando
    # el propio TEXTO forma parte del fingerprint (a diferencia del caso de
    # Listado, acá el título SÍ es texto propio del elemento, no está
    # anidado) -> dos noticias distintas ya tienen fingerprints distintos
    # de entrada y nunca llegan a compararse como "par": la vieja queda
    # suelta en AUSENTE V2 y la nueva suelta en NUEVO EN V2, una por cada
    # noticia que cambió, en vez de una sola vez agrupado. Caso real
    # (Homepage v719 mobile, módulo "últimas noticias" embebido): 5+ noticias
    # cambiaron de una corrida a la otra -> 5+ pares AUSENTE+NUEVO "GRAVE"
    # sueltos, mismo síntoma que el de Listado pero con otra causa técnica.
    # Se agrupan por selector del PADRE (mismo contenedor exacto) y se
    # emparejan por orden de aparición dentro de ese padre; el propio chequeo
    # de "_contenido_distinto" en comparar_estructura_dom decide si de verdad
    # hay que descartarlo (si el contenido no difiere, sigue como falla real).
    # OJO: esta pasada NUNCA debe tocar leftovers de identidad DÉBIL
    # (_identidad_es_debil == True), es decir, sin id real ni texto propio.
    # Esos leftovers son casi siempre un desparejo de CANTIDAD dentro de un
    # mismo grupo de fingerprint (p. ej. Listado: 20 tarjetas "article.card"
    # en V1 vs 22 en V2 porque el listado se actualizó) -> son justamente el
    # caso "AUSENTE V2 / NUEVO EN V2 por desparejo de cantidad" que la pasada
    # 1 (fingerprint) ya deja afuera A PROPÓSITO (fuera de alcance, ver fix
    # #10). Si esta tercera pasada los agrupa por selector del padre y los
    # empareja posicionalmente igual, vuelve a introducir exactamente ese
    # bug: tarjetas totalmente distintas quedan "emparejadas" solo por
    # ocupar la misma posición dentro del padre, y si _contenido_distinto
    # no tiene señal para descartarlas (texto/imagen vacíos o iguales por
    # casualidad) se reportan como GRAVE de posición/ancho falsos.
    # (Regresión real: v719 commit 332065b rompió Listado, que ya estaba en
    # 0 graves, exactamente por este motivo.)
    # Esta pasada es solo para identidad FUERTE (hay texto/id propio, pero
    # cambió de contenido entre V1 y V2, por eso el fingerprint ya no
    # coincide de entrada) — caso real: módulo "últimas noticias" embebido
    # en Homepage, con el título como texto propio directo del elemento.
    restantes_v1 = {id(it): it for it in solo_v1}
    restantes_v2 = {id(it): it for it in solo_v2}
    por_padre_v1 = defaultdict(list)
    por_padre_v2 = defaultdict(list)
    for it in solo_v1:
        if _identidad_es_debil(it):
            continue
        sel = it.get('selector') or ''
        if ' > ' in sel:
            por_padre_v1[sel.rsplit(' > ', 1)[0]].append(it)
    for it in solo_v2:
        if _identidad_es_debil(it):
            continue
        sel = it.get('selector') or ''
        if ' > ' in sel:
            por_padre_v2[sel.rsplit(' > ', 1)[0]].append(it)

    for padre, lista1 in por_padre_v1.items():
        lista2 = por_padre_v2.get(padre)
        if not lista2:
            continue
        lista1_ord = sorted(lista1, key=lambda f: f.get('order_index', 0))
        lista2_ord = sorted(lista2, key=lambda f: f.get('order_index', 0))
        n = min(len(lista1_ord), len(lista2_ord))
        for i in range(n):
            it1, it2 = lista1_ord[i], lista2_ord[i]
            pares.append((it1, it2, True))
            del restantes_v1[id(it1)]
            del restantes_v2[id(it2)]

    solo_v1 = list(restantes_v1.values())
    solo_v2 = list(restantes_v2.values())

    return pares, solo_v1, solo_v2


# =====================================================================
# NORMALIZACIÓN DE ESTILOS (antes: comparación de string exacto)
# =====================================================================

_RGB_RE = re.compile(r'rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+)\s*)?\)')

# font-weight: sinónimos que el navegador puede serializar distinto según
# si la fuente terminó de cargar (FOUT/FOIT) o según el motor de render.
_FONT_WEIGHT_SINONIMOS = {
    'normal': '400', '400': '400',
    'bold': '700', '700': '700',
}


def _normalizar_color(valor):
    """rgb(a,b,c) / rgba(a,b,c,d) -> tupla numérica redondeada, ignorando
    alpha=1 vs sin alpha (son el mismo color)."""
    if not valor:
        return None
    m = _RGB_RE.match(valor.strip())
    if not m:
        return valor.strip().lower()
    r, g, b, a = m.groups()
    alpha = float(a) if a is not None else 1.0
    return (round(float(r)), round(float(g)), round(float(b)), round(alpha, 2))


def _normalizar_font_weight(valor):
    if not valor:
        return None
    v = valor.strip().lower()
    return _FONT_WEIGHT_SINONIMOS.get(v, v)


def _normalizar_font_family(valor):
    """Compara solo la primera familia de la lista de fallback: si ambas
    corridas terminan resolviendo a la misma familia primaria, no es una
    regresión aunque el string completo del stack difiera."""
    if not valor:
        return None
    primera = valor.split(',')[0].strip().strip('"\'').lower()
    return primera


_NORMALIZADORES = {
    'color': _normalizar_color,
    'bgColor': _normalizar_color,
    'fontWeight': _normalizar_font_weight,
    'fontFamily': _normalizar_font_family,
}

# Propiedades de estilo cuyo valor es un tamaño en píxeles (getComputedStyle
# ya los devuelve resueltos, ej: "16px", "24.5px") y por lo tanto se
# comparan como NÚMERO con una tolerancia chica, no como string exacto:
# un layout puede rendear con subpíxeles de diferencia (16.0023px vs
# 16.0031px) sin que eso sea un cambio real de diseño. A diferencia de la
# tolerancia de geometría (posición/tamaño del elemento, más ruidosa por
# contenido dinámico), acá el umbral es chico a propósito: un cambio de
# font-size, padding o margin casi siempre es un valor de diseño discreto
# (14px -> 16px, 8px -> 12px), así que 1px ya es señal real.
UMBRAL_ESTILO_PIXELES_DEFAULT = 1

PIXEL_STYLE_KEYS = (
    'fontSize',
    'marginTop', 'marginRight', 'marginBottom', 'marginLeft',
    'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft',
)

_PX_RE = re.compile(r'^(-?[\d.]+)px$')


def _parse_px(valor):
    """'16px' -> 16.0. Si no es un tamaño en px resuelto (ej: 'normal',
    porcentajes sin resolver, string vacío), devuelve None: sin dato
    comparable, no se puede confirmar una diferencia."""
    if not valor:
        return None
    m = _PX_RE.match(valor.strip())
    if not m:
        return None
    return float(m.group(1))


def estilos_difieren(key, val1, val2, umbral_px=UMBRAL_ESTILO_PIXELES_DEFAULT):
    """True si, tras normalizar, los dos valores de estilo son realmente
    distintos (y no un artefacto de serialización/carga de fuente/subpíxel)."""
    if not val1 or not val2:
        return False  # falta de dato no es una diferencia confirmable
    if key in PIXEL_STYLE_KEYS:
        v1px, v2px = _parse_px(val1), _parse_px(val2)
        if v1px is None or v2px is None:
            return val1.strip() != val2.strip()  # no resuelto a px: fallback a string exacto
        return abs(v1px - v2px) > umbral_px
    normalizador = _NORMALIZADORES.get(key)
    if normalizador:
        v1n = normalizador(val1)
        v2n = normalizador(val2)
        return v1n != v2n
    return val1.strip() != val2.strip()


# =====================================================================
# COMPARACIÓN GEOMÉTRICA + DE ESTILOS
# =====================================================================

STYLE_KEYS = [
    'color', 'bgColor', 'fontSize', 'fontWeight', 'fontFamily', 'textAlign',
    'marginTop', 'marginRight', 'marginBottom', 'marginLeft',
    'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft',
]


def comparar_estructura_dom(data_v1, data_v2, umbral_pixeles=UMBRAL_PIXELES_TOLERANCIA_DEFAULT,
                             comparar_estilos=True):
    """
    Compara V1 vs V2 usando emparejamiento por fingerprint (no nth-child
    puro), tolerancia real de píxeles, y estilos normalizados.

    Devuelve una lista de "fallas individuales" (sin agrupar todavía):
    cada una es un dict con selector, tipo, v1, v2, diff, coords_v2,
    order_index (posición en el DOM de V2, para la agrupación por
    cascada) y coords_v1 (para la confirmación visual posterior).
    """
    pares, solo_v1, solo_v2 = emparejar_elementos(data_v1, data_v2)

    # Fingerprints presentes en cada versión: un AUSENTE/NUEVO cuyo
    # fingerprint existe en LAS DOS es un desparejo de cantidad de un
    # elemento repetido (ej: el ícono de play de las cards de video), no
    # un elemento que desapareció. Solo se usa como dato informativo para
    # detectar_actualizaciones_contenido.
    fps_v1 = {construir_fingerprint(it) for it in data_v1 if not elemento_excluido(it)}
    fps_v2 = {construir_fingerprint(it) for it in data_v2 if not elemento_excluido(it)}
    fps_ambas = (fps_v1 & fps_v2) - {None}

    fallas = []

    for item1, item2, debil in pares:
        # Emparejamiento sin ninguna señal de contenido (mismo tag+clase o
        # misma posición nth-child) + texto de subárbol realmente distinto
        # -> no es el mismo elemento "que cambió", son dos elementos DISTINTOS
        # que casualmente cayeron en la misma posición (caso real: tarjetas
        # de un listado de noticias en vivo, donde la noticia de ese lugar
        # cambió entre la captura de V1 y la de V2). Comparar su geometría o
        # estilo no sería un bug real, sería comparar peras con manzanas.
        if debil and _contenido_distinto(item1, item2):
            continue

        # Ambas versiones tienen el elemento oculto fuera de pantalla por el
        # propio sitio (ver elemento_fuera_de_pantalla): no se compara, sea
        # cual sea la diferencia de tamaño/posición entre esos dos offsets
        # invisibles.
        if elemento_fuera_de_pantalla(item1) and elemento_fuera_de_pantalla(item2):
            continue

        selector = item2.get('selector') or item1.get('selector')
        coords_v2 = {'x': item2['x'], 'y': item2['y'], 'width': item2['width'], 'height': item2['height']}
        coords_v1 = {'x': item1['x'], 'y': item1['y'], 'width': item1['width'], 'height': item1['height']}
        order_index = item2.get('order_index', 0)

        diff_height = abs(item1['height'] - item2['height'])
        if diff_height > umbral_pixeles:
            fallas.append(_falla(selector, 'DIFERENCIA ALTURA (H)', diff_height,
                                  item1['height'], item2['height'], coords_v2, coords_v1, order_index,
                                  delta=item2['height'] - item1['height']))

        diff_width = abs(item1['width'] - item2['width'])
        if diff_width > umbral_pixeles:
            fallas.append(_falla(selector, 'DIFERENCIA ANCHO (W)', diff_width,
                                  item1['width'], item2['width'], coords_v2, coords_v1, order_index,
                                  delta=item2['width'] - item1['width']))

        diff_y = abs(item1['y'] - item2['y'])
        if diff_y > umbral_pixeles:
            f = _falla(selector, 'DIFERENCIA POSICIÓN (Y)', diff_y,
                       item1['y'], item2['y'], coords_v2, coords_v1, order_index,
                       delta_y=item2['y'] - item1['y'], delta=item2['y'] - item1['y'])
            f.update(_datos_movido(item2))
            fallas.append(f)

        diff_x = abs(item1['x'] - item2['x'])
        if diff_x > umbral_pixeles:
            f = _falla(selector, 'DIFERENCIA POSICIÓN (X)', diff_x,
                       item1['x'], item2['x'], coords_v2, coords_v1, order_index,
                       delta=item2['x'] - item1['x'])
            f.update(_datos_movido(item2))
            fallas.append(f)

        if comparar_estilos:
            styles1 = item1.get('styles', {}) or {}
            styles2 = item2.get('styles', {}) or {}
            for key in STYLE_KEYS:
                val1, val2 = styles1.get(key), styles2.get(key)
                if _margen_sin_efecto(key, styles1, styles2, diff_x, diff_width, diff_y, diff_height, umbral_pixeles):
                    continue
                if estilos_difieren(key, val1, val2):
                    fallas.append(_falla(selector, f'DIFERENCIA ESTILO ({key.upper()})', 'N/A',
                                          val1, val2, coords_v2, coords_v1, order_index))

    for item1 in solo_v1:
        if elemento_fuera_de_pantalla(item1):
            continue
        coords_v1 = {'x': item1['x'], 'y': item1['y'], 'width': item1['width'], 'height': item1['height']}
        f = _falla(item1.get('selector'), 'AUSENTE V2', 'N/A', 'N/A', 'N/A',
                   coords_v1, coords_v1, item1.get('order_index', 0))
        f.update(_datos_contenido(item1, fps_ambas))
        fallas.append(f)

    for item2 in solo_v2:
        if elemento_fuera_de_pantalla(item2):
            continue
        coords_v2 = {'x': item2['x'], 'y': item2['y'], 'width': item2['width'], 'height': item2['height']}
        f = _falla(item2.get('selector'), 'NUEVO EN V2', 'N/A', 'N/A', 'N/A',
                   coords_v2, coords_v2, item2.get('order_index', 0))
        f.update(_datos_contenido(item2, fps_ambas))
        fallas.append(f)

    return fallas


def _margen_sin_efecto(key, styles1, styles2, diff_x, diff_width, diff_y, diff_height, umbral):
    """True si cambiaron los dos márgenes laterales en la misma medida
    (contenedor centrado) y el elemento quedó en el mismo lugar y con el
    mismo tamaño: en la página no se ve ningún cambio.
    Caso real (v753, TN Juegos desktop y El Trece Buenos Chicos mobile):
    un contenedor centrado pasaba de margen 308px a 0px a cada lado y salía
    GRAVE aunque en la captura se veía idéntico. Un cambio de UN solo
    margen (o de los dos en distinta medida) se sigue reportando."""
    if key not in ('marginLeft', 'marginRight'):
        return False
    if diff_x > umbral or diff_width > umbral:
        return False
    l1, r1 = _parse_px(styles1.get('marginLeft')), _parse_px(styles1.get('marginRight'))
    l2, r2 = _parse_px(styles2.get('marginLeft')), _parse_px(styles2.get('marginRight'))
    if None in (l1, r1, l2, r2):
        return False
    return abs(l1 - r1) <= umbral and abs(l2 - r2) <= umbral


def _datos_movido(item):
    """Tag y texto del elemento que se movió (V2). Solo informativo: se usa
    para marcar en la captura las notas que se corrieron de lugar."""
    return {'tag': item.get('tag', ''), 'texto_propio': (item.get('texto', '') or '').strip()}


def _datos_contenido(item, fps_ambas=frozenset()):
    """Datos del elemento REAL de la falla (V1 para AUSENTE, V2 para NUEVO).
    Campos extra, solo informativos: no cambian la clave (selector, tipo).
    Se usan para la etiqueta del reporte y para detectar_actualizaciones_contenido.
    Antes la etiqueta de un AUSENTE se buscaba por selector priorizando V2:
    si el listado se había corrido un lugar, ese selector en V2 apuntaba a
    OTRA nota y el reporte mostraba el título equivocado (v749 Homepage:
    decía que faltaba «Protección de cultivos…», que estaba, en vez de
    «La FIA…», que era la que realmente había salido)."""
    texto_propio = (item.get('texto', '') or '').strip()
    clase = item.get('class_attr')
    return {
        'tag': item.get('tag', ''),
        'texto_propio': texto_propio,
        'texto_etiqueta': texto_propio or (item.get('texto_subtree', '') or '').strip(),
        'clase': clase if isinstance(clase, str) else '',
        'img_src': (item.get('img_src', '') or '').strip(),
        'identidad_debil': _identidad_es_debil(item),
        'grupo_en_ambas': construir_fingerprint(item) in fps_ambas,
    }


def claves_de_ruido(fallas_base):
    """Claves (selector, tipo) de las diferencias que aparecen al comparar
    V1 contra una SEGUNDA captura de V1 (misma URL, sin ?d=). Si el sitio
    cambia solo entre dos cargas (noticias, cotizaciones, ads, rotadores),
    esas diferencias no pueden atribuirse a la versión nueva."""
    return {(f['selector'], f['tipo']) for f in fallas_base}


def filtrar_ruido(fallas, claves):
    """Descarta las fallas V1-vs-V2 cuya clave (selector, tipo) ya aparece
    como ruido en la linea base. Devuelve (fallas_filtradas, cantidad_descartada)."""
    if not claves:
        return fallas, 0
    filtradas = [f for f in fallas if (f['selector'], f['tipo']) not in claves]
    return filtradas, len(fallas) - len(filtradas)


def confirmar_fallas(fallas_reintento, claves_primera_corrida):
    """Confirmacion por reintento: de las fallas de la segunda corrida, solo
    se conservan las que YA habian aparecido en la primera (mismo selector y
    tipo). Un desfase de cache entre PROD y VNP es aleatorio y no suele
    repetirse; un cambio real de diseño aparece en las dos corridas.
    Devuelve (fallas_confirmadas, cantidad_descartada)."""
    confirmadas = [f for f in fallas_reintento
                   if (f['selector'], f['tipo']) in claves_primera_corrida]
    return confirmadas, len(fallas_reintento) - len(confirmadas)


def _falla(selector, tipo, diff, v1, v2, coords_v2, coords_v1, order_index, delta_y=None, delta=None):
    return {
        'selector': selector, 'tipo': tipo, 'diff': diff, 'v1': v1, 'v2': v2,
        'coords_v2': coords_v2, 'coords_v1': coords_v1, 'order_index': order_index,
        # 'delta_y' se mantiene por compatibilidad (código/tests viejos lo usan
        # para el tipo Y específicamente); 'delta' es el equivalente genérico
        # (con signo) para cualquier tipo agrupable en cascada (Y, H o W).
        'delta_y': delta_y,
        'delta': delta if delta is not None else delta_y,
    }


# =====================================================================
# AGRUPACIÓN POR CAUSA RAÍZ (CASCADA)
# =====================================================================

# Tipos de falla que pueden ser causa raíz de una cascada: un desplazamiento
# en Y o X (efecto dominó de un elemento anterior que cambió de tamaño,
# vertical u horizontal — ej: un carrusel/scroller horizontal donde varios
# links se corren el mismo delta de X) o un cambio de alto/ancho que se
# repite idéntico en varios selectores porque en realidad es UN solo cambio
# (ej: una fila del footer que desaparece hace que el contenedor, sus
# hermanos de igual altura y sus ancestros pierdan todos los mismos px de
# alto).
TIPOS_CASCADABLES = (
    'DIFERENCIA POSICIÓN (Y)', 'DIFERENCIA POSICIÓN (X)',
    'DIFERENCIA ALTURA (H)', 'DIFERENCIA ANCHO (W)',
)


def _es_cadena_de_ancestros(selectores):
    """
    True si cada selector de la lista es ancestro/descendiente directo del
    anterior en la jerarquía del DOM (ej: 'div:nth-child(48)',
    'div:nth-child(48) > div', 'div:nth-child(48) > div > div'). Es decir:
    es literalmente EL MISMO elemento visto en distintas profundidades de
    anidamiento (el box de un ad + su wrapper + su contenedor), no una
    coincidencia de magnitud entre selectores sin relación. Visto en el
    reporte real v719: un ad-slot solo tiene 2 niveles (no 3+), así que
    nunca llegaba a CASCADE_MIN_SIZE aunque fuera clarísimamente el mismo
    elemento.
    """
    if len(selectores) < 2:
        return False
    partes = sorted((s.split(' > ') for s in selectores if s), key=len)
    if len(partes) != len(selectores):
        return False
    for i in range(len(partes) - 1):
        corto, largo = partes[i], partes[i + 1]
        if largo[:len(corto)] != corto:
            return False
    return True


def agrupar_cascadas(fallas):
    """
    Detecta clusters de fallas que comparten (casi) el mismo delta con
    signo para un mismo tipo (Y, H o W) y NO tienen ningún otro tipo de
    diferencia para ese mismo selector. Eso es la firma de un cambio en
    cascada causado por UNA sola causa raíz (un elemento que se movió, o
    que cambió de tamaño y arrastró a sus contenedores/hermanos), no N
    regresiones independientes.

    Colapsa cada cluster de tamaño >= CASCADE_MIN_SIZE en un único
    hallazgo informativo, y deja el resto de las fallas (incluidas las que
    no entran en ningún cluster grande, o que coexisten con otro tipo de
    diferencia en el mismo selector) sin tocar.
    """
    otras_fallas = list(fallas)
    resultado_cascadas = []

    for tipo in TIPOS_CASCADABLES:
        # Selectores que tienen, ADEMÁS, un tipo de falla NO cascadeable
        # (estilo, posición X, ausente/nuevo): esos sí son un cambio real
        # propio del elemento, no "puro efecto dominó", y se tratan como
        # fallas reales (se decide sobre las fallas ORIGINALES, no sobre lo
        # que ya fue colapsado por un tipo anterior en este mismo loop).
        #
        # OJO: que un mismo elemento tenga a la vez H Y Y (o W y H) NO lo
        # descalifica — es exactamente lo esperable en un ad-slot anidado:
        # el contenedor cambia de alto (su propia causa) Y además se corre
        # en Y (efecto de lo que cambió arriba). Descalificarlo por eso
        # hacía que NINGÚN ad-slot calificara nunca para agruparse (visto
        # en el reporte real v719: 7 ad-slots x 2-3 niveles de anidamiento
        # quedaban como ~20 fallas "graves" sueltas en vez de agruparse).
        selectores_con_otra_falla = set()
        fallas_por_selector = defaultdict(list)
        for f in fallas:
            fallas_por_selector[f['selector']].append(f)
        for selector, lst in fallas_por_selector.items():
            tipos_del_selector = {f['tipo'] for f in lst}
            if tipos_del_selector - set(TIPOS_CASCADABLES):
                selectores_con_otra_falla.add(selector)

        candidatas_cascada = [
            f for f in otras_fallas
            if f['tipo'] == tipo and f['selector'] not in selectores_con_otra_falla
            and f.get('delta') is not None
        ]
        restantes = [f for f in otras_fallas if f not in candidatas_cascada]

        # Cluster por delta redondeado a un bucket de CASCADE_Y_EPSILON
        # (misma tolerancia de bucketing para Y/H/W: son todas medidas en px).
        clusters = defaultdict(list)
        for f in candidatas_cascada:
            bucket = round(f['delta'] / CASCADE_Y_EPSILON) * CASCADE_Y_EPSILON
            clusters[bucket].append(f)

        for bucket, items in clusters.items():
            cadena_ancestros = _es_cadena_de_ancestros([f['selector'] for f in items])
            if len(items) >= CASCADE_MIN_SIZE or cadena_ancestros:
                items_ordenados = sorted(items, key=lambda f: f['order_index'])
                primero = items_ordenados[0]
                resultado_cascadas.append({
                    'tipo_cascada': True,
                    'tipo': tipo,
                    'delta_y': bucket,  # compatibilidad: mismo nombre de campo para los 3 tipos
                    'cantidad': len(items),
                    'primer_selector': primero['selector'],
                    'selectores': [f['selector'] for f in items_ordenados],
                    'coords_v2': primero['coords_v2'],
                    # Solo informativo (para marcar en la captura).
                    'movidos': [{'tag': f.get('tag', ''), 'texto_propio': f.get('texto_propio', ''),
                                 'selector': f['selector'], 'coords_v2': f['coords_v2']}
                                for f in items_ordenados],
                })
            else:
                # Cluster chico: no lo tratamos como cascada, va como falla normal.
                restantes.extend(items)

        otras_fallas = restantes

    # Pass final: un contenedor que envuelve TODA la página (ej: el wrapper
    # raíz del body) cambia de alto/ancho exactamente lo mismo que la causa
    # raíz real de más abajo, porque su tamaño es la suma de su contenido.
    # Visto en varios reportes reales: "header > div > div:nth-child(3)"
    # (miles/decenas de miles de px de alto) queda como GRAVE suelto con el
    # mismo delta que una cascada ya detectada en esa misma página. Es el
    # mismo cambio visto desde la raíz, no una regresión adicional — se
    # absorbe en la cascada existente en vez de listarse aparte.
    if resultado_cascadas:
        aun_sueltas = []
        for f in otras_fallas:
            if f['tipo'] not in TIPOS_CASCADABLES or f.get('delta') is None:
                aun_sueltas.append(f)
                continue
            cascada_match = next(
                (c for c in resultado_cascadas
                 if abs(abs(c['delta_y']) - abs(f['delta'])) <= CASCADE_Y_EPSILON),
                None,
            )
            if cascada_match:
                cascada_match['cantidad'] += 1
                cascada_match['selectores'].append(f['selector'])
                if 'movidos' in cascada_match:
                    cascada_match['movidos'].append({'tag': f.get('tag', ''), 'texto_propio': f.get('texto_propio', ''),
                                                     'selector': f['selector'], 'coords_v2': f['coords_v2']})
            else:
                aun_sueltas.append(f)
        otras_fallas = aun_sueltas

    # Pass: agrupar diffs de ESTILO idénticos (mismo tipo + mismo V1 + mismo
    # V2) repetidos en muchos selectores distintos -> señal de una sola
    # causa raíz (un cambio de CSS global, ej: la clase de título de nota
    # subió de 36px a 44px), no N regresiones de estilo independientes.
    # Caso real (Homepage v719, fix #22): el mismo cambio de FONTSIZE
    # 36px->44px apareció en 16 elementos sueltos apenas desktop empezó a
    # extraer tags de texto (a/h1-h6/p/span/etc, ver fix #22) — sin esta
    # agrupación, cada titular de la portada generaba su propia línea GRAVE.
    # A diferencia de las cascadas geométricas de arriba, acá SÍ se agrupa
    # aunque el selector tenga TAMBIÉN un cambio de ALTURA/ANCHO propio: es
    # un efecto esperable de una fuente más grande sobre su propia caja
    # (no una regresión aparte), así que esos H/W del mismo selector se
    # absorben en la cascada de estilo en vez de listarse sueltos.
    estilo_por_key = defaultdict(list)
    no_estilo = []
    for f in otras_fallas:
        if f['tipo'].startswith('DIFERENCIA ESTILO'):
            estilo_por_key[(f['tipo'], f['v1'], f['v2'])].append(f)
        else:
            no_estilo.append(f)

    restantes_estilo = []
    selectores_absorbidos = set()
    for (tipo, v1, v2), items in estilo_por_key.items():
        if len(items) >= CASCADE_MIN_SIZE:
            items_ordenados = sorted(items, key=lambda f: f['order_index'])
            primero = items_ordenados[0]
            resultado_cascadas.append({
                'tipo_cascada': True,
                'tipo': tipo,
                'v1': v1,
                'v2': v2,
                'cantidad': len(items),
                'primer_selector': primero['selector'],
                'selectores': [f['selector'] for f in items_ordenados],
                'coords_v2': primero['coords_v2'],
                # A diferencia de las cascadas geométricas (Y/X/H/W), que
                # suelen ser efecto dominó benigno de contenido dinámico y
                # se muestran como "revisar" (naranja/violeta), un cambio de
                # ESTILO (fontSize/padding/margin) es siempre un cambio de
                # diseño real -> se agrupa para legibilidad (1 hallazgo en
                # vez de N) pero se sigue tratando como GRAVE (rojo), no se
                # degrada a "revisar". Pedido explícito del usuario.
                'grave': True,
            })
            selectores_absorbidos.update(f['selector'] for f in items)
        else:
            restantes_estilo.extend(items)

    otras_fallas = [
        f for f in (no_estilo + restantes_estilo)
        if not (f['selector'] in selectores_absorbidos
                and f['tipo'] in ('DIFERENCIA ALTURA (H)', 'DIFERENCIA ANCHO (W)'))
    ]

    return otras_fallas, resultado_cascadas


# =====================================================================
# ACTUALIZACIÓN DE CONTENIDO (notas que entran/salen de un listado)
# =====================================================================

# Tags de texto editorial (titular, volanta, hora). Un AUSENTE/NUEVO de
# estos tags, con texto propio, es una NOTA que cambió, no un componente.
TAGS_DE_CONTENIDO = ('a', 'span', 'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6')

# Máxima distancia (en niveles de DOM) entre la nota que salió y la que
# entró para considerarlas parte del mismo bloque/listado.
PROFUNDIDAD_BLOQUE_CONTENIDO = 6


def _es_candidata_contenido(f):
    """Titular/hora con texto propio, o link-imagen de la card (<a> sin
    texto pero con imagen, ej: a.card__image / a.card__genoa__video)."""
    if f['tipo'] not in ('AUSENTE V2', 'NUEVO EN V2') or not f.get('selector'):
        return False
    if f.get('tag') not in TAGS_DE_CONTENIDO:
        return False
    return bool(f.get('texto_propio')) or (f.get('tag') == 'a' and bool(f.get('img_src')))


def _clase_contenido(f):
    """Para emparejar lo que salió con lo que entró: mismo tag y mismo
    tipo (con texto vs solo imagen)."""
    return (f.get('tag'), bool(f.get('texto_propio')))


def _es_repetido_por_cantidad(f):
    """AUSENTE/NUEVO de un elemento sin identidad propia (sin id ni texto)
    cuyo fingerprint existe en las dos versiones: solo cambió CUÁNTOS hay
    (ej: una nota con video menos -> un ícono de play menos)."""
    return (f['tipo'] in ('AUSENTE V2', 'NUEVO EN V2')
            and f.get('identidad_debil') and f.get('grupo_en_ambas'))


def _prefijo_comun(sel1, sel2):
    p1, p2 = sel1.split(' > '), sel2.split(' > ')
    comun = []
    for a, b in zip(p1, p2):
        if a != b:
            break
        comun.append(a)
    return comun, max(len(p1), len(p2))


def _titulares_movidos(corridos, cascadas, con_otra_falla=frozenset()):
    """Coordenadas (en VNP) de los titulares que solo se corrieron de lugar:
    un recuadro por nota, para marcarlas en la captura."""
    vistos, out = set(), []
    movidos = list(corridos) + [m for c in cascadas for m in c.get('movidos', [])]
    for m in movidos:
        # Si la nota tiene además otra diferencia (tamaño, estilo), no se
        # marca como "solo corrida": esa diferencia se reporta aparte.
        if m.get('selector') in con_otra_falla:
            continue
        if m.get('tag') in ('a', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6') and m.get('texto_propio'):
            c = m['coords_v2']
            clave = (int(c['x']), int(c['y']))
            if clave not in vistos:
                vistos.add(clave)
                out.append(c)
    return out


def marcar_reubicados_mismo_texto(fallas):
    """
    Un AUSENTE y un NUEVO con el mismo tag, la misma clase y el mismo texto
    propio son el mismo elemento, que el emparejamiento no logró cruzar
    (ej. cambió un atributo data-* o la cantidad de repetidos en la página).
    Caso real (v753, TN Homepage): firmantes de opinión/podcast («Eduardo
    Lazzari», «Ariel Tarico») salían a la vez como «falta en VNP» y
    «aparece solo en VNP», GRAVE, aunque en la captura se veían iguales.
    Se marcan los dos como informativos (no se descartan: siguen listados).
    Corre DESPUÉS de detectar_actualizaciones_contenido, que tiene prioridad
    para agruparlos dentro de una actualización de contenido confirmada.
    """
    ausentes = [f for f in fallas if f['tipo'] == 'AUSENTE V2' and f.get('texto_propio')]
    nuevos = [f for f in fallas if f['tipo'] == 'NUEVO EN V2' and f.get('texto_propio')]
    usados = set()
    for a in ausentes:
        for n in nuevos:
            if id(n) in usados:
                continue
            if (n.get('tag') == a.get('tag') and n.get('clase', '') == a.get('clase', '')
                    and n.get('texto_propio') == a.get('texto_propio')):
                usados.add(id(n))
                for f in (a, n):
                    f['reubicado_mismo_texto'] = True
                    f['degradado_por_visual'] = True
                break

    # Datos que cambian en vivo (cotizaciones, porcentajes): mismo tipo de
    # elemento, en el mismo lugar del bloque, y lo único distinto es el
    # número. Caso real (v753, TN Homepage desktop): la barra de cotizaciones
    # del header pasó de «$2145.0» a «$2151.5» entre una captura y la otra
    # y cada precio salía GRAVE como «falta» + «aparece».
    def forma(sel):
        return _NTH_CHILD_RE.sub('', sel or '')

    def clase_base(f):
        return ((f.get('clase') or '').split() or [''])[0]

    ausentes = [f for f in fallas if f['tipo'] == 'AUSENTE V2' and not f.get('degradado_por_visual')
                and _DATO_NUMERICO_RE.match(f.get('texto_propio') or '')]
    nuevos = [f for f in fallas if f['tipo'] == 'NUEVO EN V2' and not f.get('degradado_por_visual')
              and _DATO_NUMERICO_RE.match(f.get('texto_propio') or '')]
    for a in ausentes:
        for n in nuevos:
            if id(n) in usados:
                continue
            if (n.get('tag') == a.get('tag') and clase_base(n) == clase_base(a)
                    and forma(n.get('selector')) == forma(a.get('selector'))):
                usados.add(id(n))
                for f in (a, n):
                    f['dato_en_vivo'] = True
                    f['degradado_por_visual'] = True
                break
    # Un dato numérico suelto (sin pareja) en el mismo lugar que otros que
    # ya se confirmaron como datos en vivo es parte del mismo widget (ej. una
    # variación «+ 0,3%» que antes era «= 0,0%» en otra posición).
    formas_vivas = {(f.get('tag'), forma(f.get('selector'))) for f in fallas if f.get('dato_en_vivo')}
    for f in ausentes + nuevos:
        if not f.get('dato_en_vivo') and (f.get('tag'), forma(f.get('selector'))) in formas_vivas:
            f['dato_en_vivo'] = True
            f['degradado_por_visual'] = True
    return fallas


_NTH_CHILD_RE = re.compile(r':nth-child\(\d+\)')
# Solo números con símbolos de moneda/porcentaje/variación, al menos un dígito.
_DATO_NUMERICO_RE = re.compile(r'^(?=.*\d)[\s$€%+\-=.,\d]+$')


def detectar_actualizaciones_contenido(fallas, cascadas):
    """
    Caso real (TN Homepage v749 desktop, «Últimas noticias»): por el ritmo
    de edición del sitio, PROD (con caché) y VNP muestran un listado
    desfasado. En VNP entra una nota nueva arriba, el resto baja un lugar y
    la última sale. Antes eso daba 4 GRAVES (titular y hora de la que salió
    + titular y hora de la que entró) y 1 cascada aparte, todo por 1 sola
    causa esperable.

    Regla (conservadora, para no ocultar bugs reales):
      - Solo AUSENTE/NUEVO de tags de texto (TAGS_DE_CONTENIDO) con texto
        propio. Contenedores (div/article/li) no califican nunca.
      - Si un ancestro del elemento también es AUSENTE/NUEVO, es un cambio
        estructural (falta o sobra un bloque) -> sigue GRAVE.
      - Tiene que haber REEMPLAZO: una que salió y otra que entró, mismo tag,
        dentro del mismo bloque (a <= PROFUNDIDAD_BLOQUE_CONTENIDO niveles).
        Un titular que falta sin otro que lo reemplace sigue GRAVE.
    Lo emparejado se saca de las fallas y se devuelve como "actualización de
    contenido" (informativa, no grave, NO se descarta: se lista en el
    reporte). Una cascada geométrica no grave con TODOS sus selectores
    dentro del bloque se agrupa adentro de la actualización (es su efecto).

    Devuelve (fallas_restantes, cascadas_restantes, actualizaciones).
    """
    estructurales = [f['selector'] for f in fallas
                     if f['tipo'] in ('AUSENTE V2', 'NUEVO EN V2') and f.get('selector')
                     and not _es_candidata_contenido(f) and not _es_repetido_por_cantidad(f)]

    def tiene_ancestro_estructural(sel):
        return any(sel.startswith(e + ' > ') for e in estructurales)

    candidatas = [f for f in fallas
                  if _es_candidata_contenido(f) and not tiene_ancestro_estructural(f['selector'])]
    salieron = sorted([f for f in candidatas if f['tipo'] == 'AUSENTE V2'], key=lambda f: f['order_index'])
    entraron = sorted([f for f in candidatas if f['tipo'] == 'NUEVO EN V2'], key=lambda f: f['order_index'])

    # Primera pasada: mismo tag y MISMO texto en lo que "salió" y lo que
    # "entró" = es el mismo elemento en otro lugar, no contenido nuevo.
    # Caso real (TN Listado v749): el firmante «Uriel Bederman» (h3) de una
    # nota que solo se corrió quedaba como AUSENTE + NUEVO, y el NUEVO salía
    # GRAVE porque el emparejamiento general lo cruzaba con otro firmante.
    # Solo se usan si caen dentro de un bloque con actualización confirmada
    # (más abajo). Si no, se liberan y siguen como estaban.
    mismo_texto = []
    reservadas = set()
    for s_ in salieron:
        for e in entraron:
            if (id(e) not in reservadas and _clase_contenido(e) == _clase_contenido(s_)
                    and e.get('texto_propio') and e.get('texto_propio') == s_.get('texto_propio')):
                comun, largo = _prefijo_comun(s_['selector'], e['selector'])
                if comun and largo - len(comun) <= PROFUNDIDAD_BLOQUE_CONTENIDO:
                    reservadas.update((id(e), id(s_)))
                    mismo_texto.append((s_, e, ' > '.join(comun)))
                    break
    salieron = [f for f in salieron if id(f) not in reservadas]
    entraron = [f for f in entraron if id(f) not in reservadas]

    bloques = {}  # prefijo -> {'salieron': [...], 'entraron': [...]}
    usadas = set()
    for s in salieron:
        mejor, mejor_prefijo = None, None
        for e in entraron:
            if id(e) in usadas or _clase_contenido(e) != _clase_contenido(s):
                continue
            comun, largo = _prefijo_comun(s['selector'], e['selector'])
            if not comun or largo - len(comun) > PROFUNDIDAD_BLOQUE_CONTENIDO:
                continue
            if mejor is None or len(comun) > len(mejor_prefijo):
                mejor, mejor_prefijo = e, comun
        if mejor is None:
            continue
        usadas.add(id(mejor))
        usadas.add(id(s))
        clave = ' > '.join(mejor_prefijo)
        b = bloques.setdefault(clave, {'salieron': [], 'entraron': []})
        b['salieron'].append(s)
        b['entraron'].append(mejor)

    if not bloques:
        return fallas, cascadas, []

    # Los "mismo texto" se agregan al bloque confirmado que los contiene.
    reubicados = defaultdict(list)
    for s_, e, comun in mismo_texto:
        destino = next((b for b in bloques if comun == b or comun.startswith(b + ' > ')), None)
        if destino is not None:
            reubicados[destino].extend([s_, e])
            usadas.update((id(s_), id(e)))

    # Elementos repetidos que solo cambiaron de cantidad (ver
    # _es_repetido_por_cantidad): con una actualización de contenido
    # confirmada en la página, son su consecuencia. Se agrupan en la
    # primera actualización en vez de quedar como GRAVE sueltos. Sin
    # actualización confirmada (return de arriba) siguen como estaban.
    repetidos = [f for f in fallas if id(f) not in usadas and _es_repetido_por_cantidad(f)]
    usadas.update(id(f) for f in repetidos)
    fallas_restantes = [f for f in fallas if id(f) not in usadas]

    actualizaciones = []
    cascadas_restantes = list(cascadas)
    for prefijo, b in bloques.items():
        entraron_b = sorted(b['entraron'], key=lambda f: f['order_index'])
        salieron_b = sorted(b['salieron'], key=lambda f: f['order_index'])
        relacionadas = [
            c for c in cascadas_restantes
            if not c.get('grave') and c.get('selectores')
            and all((s or '').startswith(prefijo + ' > ') for s in c['selectores'])
        ]
        # Contenedores del bloque que cambiaron de alto por la nota nueva
        # (ej. la nota entró con un título de 2 líneas): una cascada de ALTO
        # en la que TODOS los selectores son ancestros del bloque es el
        # mismo efecto. Y lo que está debajo se corrió exactamente ese mismo
        # delta en Y. Caso real (TN Homepage v749): «Últimas noticias» del
        # footer -> footer creció 20px y 13 elementos bajaron 20px.
        # (Un contenedor ancestro del bloque, o un hermano de uno de ellos:
        # en una fila flex, la columna de al lado se estira el mismo alto.
        # Caso real: «Descargate la app de TN», al lado de la lista.)
        def es_ancestro(sel):
            return prefijo == sel or prefijo.startswith(sel + ' > ')

        def ancestro_o_hermano(sel):
            # También lo de ADENTRO del bloque (ej. el <li> de la nota que
            # cambió de 2 líneas a 1 y achicó la lista).
            sel = sel or ''
            return (es_ancestro(sel) or sel.startswith(prefijo + ' > ')
                    or (' > ' in sel and es_ancestro(sel.rsplit(' > ', 1)[0])))

        ancestros_alto = [
            c for c in cascadas_restantes
            if c not in relacionadas and not c.get('grave') and c.get('tipo') == 'DIFERENCIA ALTURA (H)'
            and c.get('selectores')
            and all(ancestro_o_hermano(s) for s in c['selectores'])
            and any(es_ancestro(s or '') for s in c['selectores'])
        ]
        # Mismo delta y mismo sentido: si el contenedor creció, lo de
        # abajo bajó; si se achicó, subió.
        deltas_alto = {c.get('delta_y') or 0 for c in ancestros_alto} - {0}
        corridos_debajo = [
            c for c in cascadas_restantes
            if c not in relacionadas and c not in ancestros_alto and not c.get('grave')
            and c.get('tipo') == 'DIFERENCIA POSICIÓN (Y)' and c.get('delta_y')
            and any(abs(c['delta_y'] - d) <= CASCADE_Y_EPSILON for d in deltas_alto)
        ]
        relacionadas = relacionadas + ancestros_alto + corridos_debajo
        cascadas_restantes = [c for c in cascadas_restantes if c not in relacionadas]
        # Movimientos sueltos (Y/X, sin cambio de tamaño ni estilo) dentro del
        # mismo bloque: las notas que quedaron se corrieron un lugar.
        sel_con_otra = {f['selector'] for f in fallas_restantes
                        if f['tipo'] not in ('DIFERENCIA POSICIÓN (Y)', 'DIFERENCIA POSICIÓN (X)')}
        corridos = [f for f in fallas_restantes
                    if f['tipo'] in ('DIFERENCIA POSICIÓN (Y)', 'DIFERENCIA POSICIÓN (X)')
                    and (f.get('selector') or '').startswith(prefijo + ' > ')
                    and f['selector'] not in sel_con_otra]
        fallas_restantes = [f for f in fallas_restantes if f not in corridos]
        actualizaciones.append({
            'tipo_actualizacion': True,
            'bloque': prefijo,
            'salieron': salieron_b,
            'entraron': entraron_b,
            'cascadas': relacionadas,
            'repetidos': [],
            'reubicados': reubicados.get(prefijo, []),
            'corridos': corridos,
            'notas_corridas': _titulares_movidos(corridos, relacionadas, sel_con_otra),
            'coords_v2': entraron_b[0]['coords_v2'],
        })
    actualizaciones[0]['repetidos'] = repetidos

    return fallas_restantes, cascadas_restantes, actualizaciones


# =====================================================================
# CONFIRMACIÓN VISUAL (crop + diff) — requiere cv2/numpy, opcional
# =====================================================================

def _crop_seguro(img, x, y, w, h):
    alto, ancho = img.shape[:2]
    x1, y1 = max(0, int(x)), max(0, int(y))
    x2, y2 = min(ancho, int(x + w)), min(alto, int(y + h))
    if x2 <= x1 or y2 <= y1:
        return None
    return img[y1:y2, x1:x2]


def diferencia_visual_normalizada(img_v1, img_v2, coords_v1, coords_v2):
    """
    Recorta la región de la falla en V1 y en V2, las lleva al mismo
    tamaño y devuelve la fracción de diferencia (0 = idéntico, 1 = todo
    distinto). Se usa para degradar una falla "grave" por DOM cuando el
    contenido visual de esa región no cambió realmente (p. ej. cambió un
    atributo invisible, o el nth-child viejo apuntaba a algo levemente
    distinto pero visualmente igual).
    """
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None  # sin cv2 no podemos confirmar; el caller debe asumir "no confirmado"

    crop1 = _crop_seguro(img_v1, coords_v1['x'], coords_v1['y'], coords_v1['width'], coords_v1['height'])
    crop2 = _crop_seguro(img_v2, coords_v2['x'], coords_v2['y'], coords_v2['width'], coords_v2['height'])
    if crop1 is None or crop2 is None:
        return None

    alto_ref, ancho_ref = crop1.shape[:2]
    if alto_ref == 0 or ancho_ref == 0:
        return None
    crop2_resized = cv2.resize(crop2, (ancho_ref, alto_ref))

    diff = cv2.absdiff(crop1, crop2_resized)
    return float(np.mean(diff)) / 255.0


# Corrimiento vertical máximo (px) a probar al comparar la MISMA zona en
# PROD y VNP para un AUSENTE/NUEVO sin identidad propia: si el resto de la
# página se corrió unos px (cascada chica), la zona igual tiene que coincidir.
DESPLAZAMIENTO_MAX_ZONA = 12


def _confirmar_ausente_nuevo_debil(img_v1, img_v2, f, umbral):
    """
    AUSENTE/NUEVO de un elemento sin id ni texto propio (un wrapper, un
    contenedor de imagen como aspect_ratio__container, etc.): esos se
    emparejan por orden de aparición en toda la página, así que si en
    OTRO lugar hay uno más o uno menos, el que sobra queda marcado como
    "nuevo"/"falta" aunque en su zona no haya cambiado nada.
    Caso real (El Trece desktop v749, Recipe Cuccinare): G4 «Aparece solo
    en el VNP» sobre la imagen de una receta que se ve igual en las dos.
    Se compara la MISMA zona de la página en PROD y en VNP (probando
    corrimientos chicos en Y). Si se ve igual, se degrada a informativo.
    Si el elemento de verdad falta o es nuevo, esa zona se ve distinta y
    sigue GRAVE.
    """
    c = f.get('coords_v2') or {}
    if not c.get('width') or not c.get('height'):
        return
    mejor = None
    for dy in range(-DESPLAZAMIENTO_MAX_ZONA, DESPLAZAMIENTO_MAX_ZONA + 1, 2):
        c1 = dict(c, y=c['y'] + dy)
        ratio = diferencia_visual_normalizada(img_v1, img_v2, c1, c)
        if ratio is not None and (mejor is None or ratio < mejor):
            mejor = ratio
    if mejor is None:
        return
    f['confirmado_visualmente'] = mejor
    if mejor < umbral:
        f['degradado_por_visual'] = True


def confirmar_visualmente(img_v1, img_v2, fallas, umbral=UMBRAL_DIFERENCIA_VISUAL):
    """
    Para cada falla de tipo dimensión/posición (no estilo, no ausente/
    nuevo, no cascada), corre el diff visual y, si por debajo del umbral,
    la reclasifica como 'informativo' en vez de 'grave'.

    Devuelve la misma lista de fallas con un campo nuevo 'confirmado_visualmente'.
    """
    tipos_confirmables = {
        'DIFERENCIA ALTURA (H)', 'DIFERENCIA ANCHO (W)',
        'DIFERENCIA POSICIÓN (Y)', 'DIFERENCIA POSICIÓN (X)',
    }
    for f in fallas:
        f.setdefault('confirmado_visualmente', None)
        if f['tipo'] in ('AUSENTE V2', 'NUEVO EN V2') and f.get('identidad_debil'):
            _confirmar_ausente_nuevo_debil(img_v1, img_v2, f, umbral)
            continue
        if f['tipo'] not in tipos_confirmables:
            continue
        ratio = diferencia_visual_normalizada(img_v1, img_v2, f['coords_v1'], f['coords_v2'])
        if ratio is None:
            continue
        f['confirmado_visualmente'] = ratio
        if ratio < umbral:
            f['degradado_por_visual'] = True
    return fallas


# =====================================================================
# CLASIFICACIÓN DE GRAVEDAD Y CONSOLIDACIÓN FINAL
# =====================================================================

def clasificar_gravedad(fallas_selector):
    """
    Dado el conjunto de fallas de UN selector, decide la gravedad:
      - grave: AUSENTE/NUEVO, o cambio de dimensión/estilo confirmado
        visualmente (no degradado).
      - informativo: la diferencia fue degradada por confirmación visual
        (el DOM cambió pero visualmente es igual) o es puro reordenamiento
        sin cambio real de contenido.
      - menor: cambios de posición sin cambio de dimensión (efecto dominó
        chico, no agrupado en cascada).
    """
    tipos = [f['tipo'] for f in fallas_selector]

    if any(t in ('AUSENTE V2', 'NUEVO EN V2') for t in tipos):
        # Solo baja a informativo si TODOS sus AUSENTE/NUEVO se vieron
        # iguales en la imagen (ver _confirmar_ausente_nuevo_debil, que
        # solo aplica a elementos sin id ni texto propio).
        an = [f for f in fallas_selector if f['tipo'] in ('AUSENTE V2', 'NUEVO EN V2')]
        if all(f.get('degradado_por_visual') for f in an):
            otras = [f for f in fallas_selector if f not in an]
            if all(f.get('degradado_por_visual') or not ('ALTURA' in f['tipo'] or 'ANCHO' in f['tipo']
                                                         or 'ESTILO' in f['tipo']) for f in otras):
                return 'informativo'
        return 'grave'

    hay_dimension_o_estilo = any(
        'ALTURA' in t or 'ANCHO' in t or 'ESTILO' in t for t in tipos
    )
    if hay_dimension_o_estilo:
        # Si TODAS las fallas de dimensión/estilo fueron degradadas por
        # confirmación visual, no es grave.
        relevantes = [f for f in fallas_selector if 'ALTURA' in f['tipo'] or 'ANCHO' in f['tipo'] or 'ESTILO' in f['tipo']]
        if relevantes and all(f.get('degradado_por_visual') for f in relevantes):
            return 'informativo'
        return 'grave'

    return 'menor'


def consolidar_fallas(fallas):
    """
    Agrupa las fallas individuales (ya pasadas por cascada + confirmación
    visual) por selector, en el mismo formato que consumía el reporte
    HTML original: una entrada por selector con su gravedad final.
    """
    agrupadas = defaultdict(list)
    for f in fallas:
        agrupadas[f['selector']].append(f)

    resultado = []
    for selector, lst in agrupadas.items():
        gravedad = clasificar_gravedad(lst)
        resultado.append({
            'selector': selector,
            'gravedad': gravedad,
            'fallas': lst,
            'coords_v2': lst[0]['coords_v2'],
        })
    return resultado
