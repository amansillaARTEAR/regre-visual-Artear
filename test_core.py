"""
Tests offline de la lógica pura (sin Selenium, sin red).
Corren contra datos sintéticos que reproducen los patrones de falsos
positivos vistos en Reporte_DOM_Estructural_v719_20260915_094945.html:
  - cascada de nth-child al insertar una nota en un listado
  - desplazamiento en cascada por un ad que cambió de alto
  - contenido de terceros (Teads) que aparece/desaparece
  - diferencia de estilo por fuente no cargada (FOUT) -> normaliza igual
  - scrollbar (12-15px de ancho) -> ejemplo de por qué la tolerancia > 0 ayuda
"""

import regre_visual_tn_core as core


def item(tag, selector, x, y, w, h, id_attr='', class_attr='', texto='', styles=None,
         data_attrs='', order_index=0, texto_subtree='', img_src='', iframe_src=''):
    return {
        'tag': tag, 'selector': selector, 'x': x, 'y': y, 'width': w, 'height': h,
        'id_attr': id_attr, 'class_attr': class_attr, 'texto': texto,
        'styles': styles or {}, 'data_attrs': data_attrs, 'order_index': order_index,
        'texto_subtree': texto_subtree, 'img_src': img_src, 'iframe_src': iframe_src,
    }


def test_fingerprint_evita_cascada_por_insercion():
    """
    Caso Listado/Juegos del reporte real: se inserta una nota nueva en la
    posición 4, y con nth-child puro TODO lo que viene después cambia de
    selector. Con fingerprint (tag+clases+texto), los artículos existentes
    deben seguir matcheando aunque su índice haya cambiado.
    """
    v1 = [
        item('article', 'article:nth-child(1)', 0, 0, 300, 100, class_attr='card', texto='Nota A', order_index=0),
        item('article', 'article:nth-child(2)', 0, 100, 300, 100, class_attr='card', texto='Nota B', order_index=1),
        item('article', 'article:nth-child(3)', 0, 200, 300, 100, class_attr='card', texto='Nota C', order_index=2),
    ]
    # V2: se insertó "Nota Nueva" al principio -> todo se corre, y con
    # nth-child el selector de B y C cambiaría, pero el fingerprint (texto)
    # sigue siendo el mismo.
    v2 = [
        item('article', 'article:nth-child(1)', 0, 0, 300, 100, class_attr='card', texto='Nota Nueva', order_index=0),
        item('article', 'article:nth-child(2)', 0, 100, 300, 100, class_attr='card', texto='Nota A', order_index=1),
        item('article', 'article:nth-child(3)', 0, 200, 300, 100, class_attr='card', texto='Nota B', order_index=2),
        item('article', 'article:nth-child(4)', 0, 300, 300, 100, class_attr='card', texto='Nota C', order_index=3),
    ]

    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    tipos = [f['tipo'] for f in fallas]

    # Con fingerprint: Nota A, B, C matchean por texto (aunque cambien de
    # posición), y solo "Nota Nueva" debería aparecer como NUEVO EN V2.
    nuevos = [f for f in fallas if f['tipo'] == 'NUEVO EN V2']
    ausentes = [f for f in fallas if f['tipo'] == 'AUSENTE V2']

    assert len(nuevos) == 1, f"Esperaba 1 NUEVO EN V2 (Nota Nueva), obtuve {len(nuevos)}: {tipos}"
    assert len(ausentes) == 0, f"No debería haber AUSENTE V2 (todo lo viejo sigue matcheando por texto), obtuve {len(ausentes)}"
    print("OK: fingerprint evita cascada de AUSENTE/NUEVO por inserción de un elemento")


def test_masking_excluye_ads_y_terceros():
    """Caso Article del reporte real: aparece/desaparece un bloque de
    Teads. Con masking, no debería generar ninguna falla."""
    v1 = [
        item('div', 'div:nth-child(5)', 0, 0, 300, 100, class_attr='content', texto='Cuerpo de la nota'),
    ]
    v2 = [
        item('div', 'div:nth-child(5)', 0, 0, 300, 100, class_attr='content', texto='Cuerpo de la nota'),
        item('div', 'div:nth-child(6)', 0, 100, 300, 250, id_attr='teads-inread', class_attr='teads-inread-item'),
    ]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    assert len(fallas) == 0, f"El bloque de Teads debería estar excluido por masking, pero generó: {fallas}"
    print("OK: masking excluye bloques de Teads/terceros de la comparación")


def test_masking_excluye_controles_de_video_bmpui():
    """Caso Vivo del reporte real v721/mobile: el 100% de las 138 fallas
    graves eran controles del reproductor Bitmovin (ids bmpui-id-*), que
    cambian de tamaño/posición según el estado de reproducción en el
    momento exacto de la captura, no porque el sitio haya cambiado."""
    v1 = [
        item('div', 'div#player', 0, 0, 485, 300, id_attr='player', class_attr='video-wrapper',
             texto='reproductor'),
        item('div', 'div#bmpui-id-129', 0, 300, 485, 36, id_attr='bmpui-id-129',
             texto='controles'),
    ]
    v2 = [
        item('div', 'div#player', 0, 0, 485, 300, id_attr='player', class_attr='video-wrapper',
             texto='reproductor'),
        item('div', 'div#bmpui-id-129', 0, 300, 449, 18, id_attr='bmpui-id-129',
             texto='controles'),
    ]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    assert len(fallas) == 0, f"Los controles bmpui deberían estar excluidos por masking, pero generó: {fallas}"
    print("OK: masking excluye controles del reproductor de video (bmpui) de la comparación")


def test_cascada_por_altura_de_ad_se_colapsa():
    """
    Caso Podcast del reporte real: un ad pasa de 250 a 600px de alto, y
    TODOS los elementos debajo se corren exactamente esos 350px. Debería
    colapsarse en un solo hallazgo de cascada, no en 30 fallas sueltas.
    """
    v1 = [item('div', f'div:nth-child({i})', 0, i * 100, 300, 100,
                class_attr=f'block-{i}', texto=f'contenido {i}', order_index=i)
          for i in range(1, 8)]
    v2 = [item('div', f'div:nth-child({i})', 0, i * 100 + 350, 300, 100,
                class_attr=f'block-{i}', texto=f'contenido {i}', order_index=i)
          for i in range(1, 8)]

    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    otras, cascadas = core.agrupar_cascadas(fallas)

    assert len(cascadas) == 1, f"Esperaba 1 cluster de cascada, obtuve {len(cascadas)}"
    assert cascadas[0]['cantidad'] == 7, f"Esperaba 7 elementos en la cascada, obtuve {cascadas[0]['cantidad']}"
    assert abs(cascadas[0]['delta_y'] - 350) <= core.CASCADE_Y_EPSILON
    assert len(otras) == 0, "No debería quedar ninguna falla suelta de posición Y fuera de la cascada"
    print("OK: cascada de 7 elementos por un mismo delta de Y se colapsa en 1 hallazgo")


def test_cascada_pequena_no_se_colapsa():
    """Un cluster de solo 2 elementos no debería tratarse como cascada
    (el umbral es CASCADE_MIN_SIZE=3): dos coincidencias podrían ser azar."""
    v1 = [item('div', f'div:nth-child({i})', 0, i * 100, 300, 100,
                class_attr=f'block-{i}', texto=f'x{i}', order_index=i) for i in range(1, 3)]
    v2 = [item('div', f'div:nth-child({i})', 0, i * 100 + 20, 300, 100,
                class_attr=f'block-{i}', texto=f'x{i}', order_index=i) for i in range(1, 3)]

    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    otras, cascadas = core.agrupar_cascadas(fallas)
    assert len(cascadas) == 0
    assert len(otras) == 2
    print("OK: cluster de 2 elementos no se trata como cascada (queda como fallas individuales)")


def test_cascada_por_altura_de_footer_se_colapsa():
    """
    Caso Homepage del reporte real v721: una fila del footer desaparece y
    el contenedor, sus 3 columnas hermanas (de igual alto por flexbox) y su
    ancestro pierden todos exactamente 20px de alto. Antes se reportaban
    como 4+ fallas graves independientes; deberían colapsarse en 1 cascada
    de tipo ALTURA (H), igual que ya pasaba para POSICIÓN (Y)."""
    nombres = ['footer-wrap', 'footer-col-1', 'footer-col-2', 'footer-col-3']
    v1 = [item('div', f'footer > div:nth-child({i})', 0, 0, 300, 300,
                class_attr=nombre, texto=nombre, order_index=i)
          for i, nombre in enumerate(nombres, start=1)]
    v2 = [item('div', f'footer > div:nth-child({i})', 0, 0, 300, 280,
                class_attr=nombre, texto=nombre, order_index=i)
          for i, nombre in enumerate(nombres, start=1)]

    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    otras, cascadas = core.agrupar_cascadas(fallas)

    assert len(cascadas) == 1, f"Esperaba 1 cluster de cascada por altura, obtuve {len(cascadas)}"
    assert cascadas[0]['tipo'] == 'DIFERENCIA ALTURA (H)'
    assert cascadas[0]['cantidad'] == 4, f"Esperaba 4 elementos en la cascada, obtuve {cascadas[0]['cantidad']}"
    assert abs(cascadas[0]['delta_y'] - (-20)) <= core.CASCADE_Y_EPSILON
    assert len(otras) == 0, "No debería quedar ninguna falla suelta de altura fuera de la cascada"
    print("OK: cascada de 4 elementos por un mismo delta de altura (footer) se colapsa en 1 hallazgo")


def test_falla_suelta_de_wrapper_de_pagina_se_absorbe_en_cascada():
    """Caso Homepage/Elecciones del reporte real v719: un cambio de
    contenido más abajo genera una cascada de posición Y de varios
    elementos, y ADEMÁS el contenedor que envuelve toda la página (altura
    de decenas de miles de px) aparece con un cambio de alto EXACTAMENTE
    igual al delta de esa cascada. Es el mismo cambio visto desde la raíz,
    no una falla independiente: debe absorberse en la cascada, no quedar
    como GRAVE suelto."""
    v1 = [item('div', f'div:nth-child({i})', 0, i * 100, 300, 100,
                class_attr=f'block-{i}', texto=f'contenido {i}', order_index=i)
          for i in range(1, 8)]
    v2 = [item('div', f'div:nth-child({i})', 0, i * 100 + 16, 300, 100,
                class_attr=f'block-{i}', texto=f'contenido {i}', order_index=i)
          for i in range(1, 8)]
    # El wrapper de toda la página: mismo delta (16px) pero de ALTURA, no de Y.
    v1.append(item('div', 'header > div > div:nth-child(3)', 0, 0, 50000, 44367,
                    id_attr='page-wrapper', texto='wrapper', order_index=0))
    v2.append(item('div', 'header > div > div:nth-child(3)', 0, 0, 50000, 44383,
                    id_attr='page-wrapper', texto='wrapper', order_index=0))

    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    otras, cascadas = core.agrupar_cascadas(fallas)

    assert len(cascadas) == 1, f"Esperaba 1 cascada, obtuve {len(cascadas)}"
    assert cascadas[0]['cantidad'] == 8, f"Esperaba 7 elementos + el wrapper = 8, obtuve {cascadas[0]['cantidad']}"
    assert not any('page-wrapper' in (f['selector'] or '') for f in otras), \
        "El wrapper de página debería haberse absorbido en la cascada, no quedar suelto"
    print("OK: falla suelta del wrapper de página se absorbe en la cascada existente en vez de listarse como GRAVE aparte")


def test_cascada_por_altura_no_se_descalifica_por_tener_tambien_y():
    """Caso real v719: un ad-slot anidado (el div del ad, su wrapper y su
    contenedor) cambia de alto en los 3 niveles por el mismo delta, y CADA
    nivel además tiene su propio corrimiento de Y (efecto normal de que algo
    más arriba también cambió). Antes, tener Y ademas de H descalificaba al
    selector de agruparse por H — así que NINGÚN ad-slot se agrupaba nunca
    y quedaban ~3 fallas GRAVE sueltas por cada ad, todas "diciendo lo
    mismo". Deben colapsarse en 1 cascada de tipo H igual que el resto."""
    nombres = ['ad-outer', 'ad-wrapper', 'ad-inner']
    v1 = [item('div', f'main > div:nth-child(48){suf}', 0, 15000 + i * 10, 300, 600,
                class_attr=nombre, texto=nombre, order_index=i)
          for i, (nombre, suf) in enumerate(zip(nombres, ['', ' > div', ' > div > div']))]
    v2 = [item('div', f'main > div:nth-child(48){suf}', 0, 15086 + i * 10, 300, 686,
                class_attr=nombre, texto=nombre, order_index=i)
          for i, (nombre, suf) in enumerate(zip(nombres, ['', ' > div', ' > div > div']))]

    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    otras, cascadas = core.agrupar_cascadas(fallas)

    cascadas_h = [c for c in cascadas if c.get('tipo') == 'DIFERENCIA ALTURA (H)']
    assert len(cascadas_h) == 1, f"Esperaba 1 cascada de altura, obtuve {len(cascadas_h)}: {cascadas}"
    assert cascadas_h[0]['cantidad'] == 3
    print("OK: un ad-slot anidado con H+Y a la vez en cada nivel igual se agrupa por altura")


def test_cascada_de_2_se_colapsa_si_es_cadena_de_ancestros():
    """Caso real v719 (después del fix anterior): un ad-slot con solo 2
    niveles de anidamiento (el div y su hijo directo) comparte el mismo
    delta de alto, pero como son solo 2 no llegaba a CASCADE_MIN_SIZE=3 y
    quedaba como 2 fallas GRAVE sueltas — aun siendo obviamente el MISMO
    elemento. Si los selectores forman una cadena ancestro→hijo, alcanza
    con 2 para colapsar (no es coincidencia de magnitud, es el mismo caja)."""
    v1 = [
        item('div', 'main > div:nth-child(72)', 0, 15000, 1200, 737.97, order_index=1, texto='ad'),
        item('div', 'main > div:nth-child(72) > div', 0, 15000, 1200, 737.97, order_index=2, texto='ad-inner'),
    ]
    v2 = [
        item('div', 'main > div:nth-child(72)', 0, 15000, 1200, 786.98, order_index=1, texto='ad'),
        item('div', 'main > div:nth-child(72) > div', 0, 15000, 1200, 786.98, order_index=2, texto='ad-inner'),
    ]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    otras, cascadas = core.agrupar_cascadas(fallas)
    assert len(cascadas) == 1, f"Esperaba 1 cascada, obtuve {len(cascadas)}: fallas sueltas={otras}"
    assert cascadas[0]['cantidad'] == 2
    assert len(otras) == 0
    print("OK: 2 elementos en cadena ancestro-hijo con el mismo delta se colapsan aunque sean solo 2")


def test_id_real_evita_ausente_nuevo_por_contenido_dinamico():
    """Caso real v719: 'Vivo' tiene un reproductor de video en vivo cuyo
    contenido interno se inicializa de forma asíncrona — en V1 la captura
    lo agarra vacío/negro (sin texto todavía) y en V2 ya cargado (con el
    logo/texto). Antes esto rompía el fingerprint (basado en texto) y el
    div#player quedaba como AUSENTE V2 + NUEVO EN V2 (2 fallas GRAVE) en
    vez de matchear como el mismo elemento. Con id real, debe matchear
    (y al no cambiar tamaño/posición, no generar ninguna falla)."""
    v1 = [item('div', 'div#player', 100, 200, 974, 547, id_attr='player', texto='')]
    v2 = [item('div', 'div#player', 100, 200, 974, 547, id_attr='player', texto='TN en vivo')]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    assert len(fallas) == 0, f"div#player debería matchear por id y no generar fallas, obtuve: {fallas}"
    print("OK: un id real evita el falso AUSENTE+NUEVO cuando el contenido interno cambia por carga asíncrona")


def test_cascada_por_posicion_x_se_colapsa():
    """Caso real v719 (Homepage): un carrusel horizontal de links se corre
    todo el mismo delta de X (370.03px) porque algo antes de él cambió de
    ancho — igual que la cascada de Y, pero en el eje horizontal. Antes,
    'DIFERENCIA POSICIÓN (X)' no estaba en TIPOS_CASCADABLES, así que
    ninguna cascada horizontal se agrupaba nunca: quedaban N fallas MENOR
    sueltas 'diciendo lo mismo' (visto: ~15 links con Diff idéntico)."""
    v1 = [item('a', f'nav > a:nth-child({i})', i * 200, 50, 180, 40,
                class_attr=f'link-{i}', texto=f'link {i}', order_index=i)
          for i in range(1, 8)]
    v2 = [item('a', f'nav > a:nth-child({i})', i * 200 + 370, 50, 180, 40,
                class_attr=f'link-{i}', texto=f'link {i}', order_index=i)
          for i in range(1, 8)]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    otras, cascadas = core.agrupar_cascadas(fallas)
    cascadas_x = [c for c in cascadas if c.get('tipo') == 'DIFERENCIA POSICIÓN (X)']
    assert len(cascadas_x) == 1, f"Esperaba 1 cascada de X, obtuve {len(cascadas_x)}: {cascadas}"
    assert cascadas_x[0]['cantidad'] == 7
    assert len(otras) == 0
    print("OK: un carrusel horizontal que se corre en X se colapsa en 1 cascada, igual que en Y")


def test_estilo_normaliza_font_weight_y_color():
    """Caso: FOUT/FOIT hace que V1 diga font-weight:normal y V2 diga 400
    (son lo mismo), y que el color venga como rgb(0,0,0) vs rgba(0,0,0,1)
    (también son lo mismo). No debería marcarse como diferencia."""
    v1 = [item('p', 'p:nth-child(1)', 0, 0, 100, 20, class_attr='texto', texto='hola',
                styles={'color': 'rgb(0, 0, 0)', 'fontWeight': 'normal', 'fontSize': '14px',
                        'fontFamily': 'Arial, sans-serif', 'bgColor': '', 'textAlign': 'left'})]
    v2 = [item('p', 'p:nth-child(1)', 0, 0, 100, 20, class_attr='texto', texto='hola',
                styles={'color': 'rgba(0, 0, 0, 1)', 'fontWeight': '400', 'fontSize': '14px',
                        'fontFamily': 'Arial, Helvetica, sans-serif', 'bgColor': '', 'textAlign': 'left'})]

    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    estilos = [f for f in fallas if 'ESTILO' in f['tipo']]
    assert len(estilos) == 0, f"No debería haber diferencia de estilo tras normalizar, obtuve: {estilos}"
    print("OK: normalización de estilos evita falsos positivos de FOUT/color/font-family")


def test_estilo_real_si_se_detecta():
    """Control: un cambio de color real (rojo vs negro) SÍ debe marcarse."""
    v1 = [item('p', 'p:nth-child(1)', 0, 0, 100, 20, class_attr='texto', texto='hola',
                styles={'color': 'rgb(0, 0, 0)', 'fontWeight': '400', 'fontSize': '14px',
                        'fontFamily': 'Arial', 'bgColor': '', 'textAlign': 'left'})]
    v2 = [item('p', 'p:nth-child(1)', 0, 0, 100, 20, class_attr='texto', texto='hola',
                styles={'color': 'rgb(255, 0, 0)', 'fontWeight': '400', 'fontSize': '14px',
                        'fontFamily': 'Arial', 'bgColor': '', 'textAlign': 'left'})]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    estilos = [f for f in fallas if 'ESTILO' in f['tipo']]
    assert len(estilos) == 1, f"Un cambio real de color debería detectarse, obtuve: {estilos}"
    print("OK: un cambio de estilo real (no artefacto) sigue detectándose")


def test_fontsize_real_se_detecta():
    """Caso reportado por el usuario: un título se ve visiblemente más
    grande en V2 (14px -> 18px de font-size real). Debe detectarse como
    DIFERENCIA ESTILO (FONTSIZE) y clasificarse GRAVE."""
    v1 = [item('h2', 'h2:nth-child(1)', 0, 0, 300, 20, texto='Título de la nota',
                styles={'fontSize': '14px'})]
    v2 = [item('h2', 'h2:nth-child(1)', 0, 0, 300, 26, texto='Título de la nota',
                styles={'fontSize': '18px'})]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    fontsize = [f for f in fallas if f['tipo'] == 'DIFERENCIA ESTILO (FONTSIZE)']
    assert len(fontsize) == 1, f"Un cambio real de fontSize debería detectarse, obtuve: {fallas}"
    consolidado = core.consolidar_fallas(fallas)
    grave = next(c for c in consolidado if c['selector'] == 'h2:nth-child(1)')
    assert grave['gravedad'] == 'grave', f"Un fontSize distinto debería ser grave, fue: {grave['gravedad']}"
    print("OK: un cambio real de font-size se detecta y se clasifica como grave")


def test_fontsize_subpixel_no_genera_ruido():
    """El navegador puede rendear el mismo font-size con subpíxeles de
    diferencia (16.0023px vs 16.0031px) sin que sea un cambio real de
    diseño. Con tolerancia de 1px esto no debe marcarse."""
    v1 = [item('h2', 'h2:nth-child(1)', 0, 0, 300, 20, texto='Título',
                styles={'fontSize': '16.0023px'})]
    v2 = [item('h2', 'h2:nth-child(1)', 0, 0, 300, 20, texto='Título',
                styles={'fontSize': '16.0031px'})]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    fontsize = [f for f in fallas if 'FONTSIZE' in f['tipo']]
    assert len(fontsize) == 0, f"Subpíxel de fontSize no debería marcarse, obtuve: {fallas}"
    print("OK: diferencia de subpíxel en font-size (redondeo del navegador) no genera ruido")


def test_padding_y_margin_reales_se_detectan():
    """Pedido explícito del usuario: además de font-size, validar padding y
    margin. Un cambio real de padding-top y de margin-left debe reportarse
    como su propia DIFERENCIA ESTILO."""
    v1 = [item('div', 'div.card', 0, 0, 300, 100, class_attr='card', texto='',
                texto_subtree='Nota A',
                styles={'paddingTop': '8px', 'marginLeft': '0px'})]
    v2 = [item('div', 'div.card', 0, 0, 300, 100, class_attr='card', texto='',
                texto_subtree='Nota A',
                styles={'paddingTop': '16px', 'marginLeft': '12px'})]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    tipos = {f['tipo'] for f in fallas}
    assert 'DIFERENCIA ESTILO (PADDINGTOP)' in tipos, f"Debería detectar el cambio de padding-top, obtuve: {tipos}"
    assert 'DIFERENCIA ESTILO (MARGINLEFT)' in tipos, f"Debería detectar el cambio de margin-left, obtuve: {tipos}"
    print("OK: cambios reales de padding y margin se detectan como diferencias de estilo propias")


def test_padding_subpixel_no_genera_ruido():
    """Igual que con font-size: un padding con subpíxeles de diferencia
    por redondeo de layout no debe marcarse como cambio real."""
    v1 = [item('div', 'div.card', 0, 0, 300, 100, class_attr='card', texto='card',
                styles={'paddingTop': '8.0012px'})]
    v2 = [item('div', 'div.card', 0, 0, 300, 100, class_attr='card', texto='card',
                styles={'paddingTop': '8.0009px'})]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    paddings = [f for f in fallas if 'PADDING' in f['tipo']]
    assert len(paddings) == 0, f"Subpíxel de padding no debería marcarse, obtuve: {fallas}"
    print("OK: diferencia de subpíxel en padding (redondeo de layout) no genera ruido")


def test_cascada_de_estilo_agrupa_cambio_global_de_fontsize():
    """Caso real (Homepage v719, fix #22/#23): al empezar a extraer tags de
    texto en desktop, un cambio de CSS global (la clase de título de nota
    subió de 36px a 44px) apareció como 16 GRAVE sueltos, uno por cada
    titular de la portada, en vez de 1 sola causa raíz. Con >= 3 elementos
    con el MISMO tipo+V1+V2 de estilo, deben agruparse en 1 cascada."""
    v1 = [item('h2', f'h2:nth-child({i})', 0, i * 100, 300, 40, texto=f'Nota {i}',
                order_index=i, styles={'fontSize': '36px'})
          for i in range(5)]
    v2 = [item('h2', f'h2:nth-child({i})', 0, i * 100, 300, 50, texto=f'Nota {i}',
                order_index=i, styles={'fontSize': '44px'})
          for i in range(5)]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    sueltas, cascadas = core.agrupar_cascadas(fallas)

    cascadas_estilo = [c for c in cascadas if c.get('tipo') == 'DIFERENCIA ESTILO (FONTSIZE)']
    assert len(cascadas_estilo) == 1, f"Debería colapsar en 1 cascada de estilo, obtuve: {cascadas_estilo}"
    assert cascadas_estilo[0]['cantidad'] == 5
    assert cascadas_estilo[0]['v1'] == '36px' and cascadas_estilo[0]['v2'] == '44px'
    # Pedido explícito del usuario: un cambio de estilo real (fontSize,
    # padding, margin) es SIEMPRE grave, aunque se agrupe para legibilidad —
    # nunca se degrada a "revisar" como las cascadas geométricas.
    assert cascadas_estilo[0]['grave'] is True, "Una cascada de estilo debe marcarse como GRAVE (rojo)"

    sueltas_fontsize = [f for f in sueltas if f['tipo'] == 'DIFERENCIA ESTILO (FONTSIZE)']
    assert len(sueltas_fontsize) == 0, "No debería quedar ningún FONTSIZE suelto fuera de la cascada"
    # El cambio de alto (H) asociado a cada elemento (efecto esperable de una
    # fuente más grande) también se absorbe, no queda como GRAVE aparte.
    sueltas_altura = [f for f in sueltas if f['tipo'] == 'DIFERENCIA ALTURA (H)']
    assert len(sueltas_altura) == 0, f"La altura asociada al fontSize debería absorberse, obtuve: {sueltas_altura}"
    print("OK: un cambio de fontSize repetido en muchos elementos se agrupa en 1 cascada de estilo")


def test_cambio_de_estilo_aislado_no_se_agrupa_en_cascada():
    """Si el mismo tipo+V1+V2 de estilo aparece en pocos elementos (menos
    que CASCADE_MIN_SIZE), no es una señal de causa global — debe seguir
    reportándose como fallas GRAVE sueltas, no forzarse a una cascada."""
    v1 = [item('h2', f'h2:nth-child({i})', 0, i * 100, 300, 40, texto=f'Nota {i}',
                order_index=i, styles={'fontSize': '36px'})
          for i in range(2)]
    v2 = [item('h2', f'h2:nth-child({i})', 0, i * 100, 300, 40, texto=f'Nota {i}',
                order_index=i, styles={'fontSize': '44px'})
          for i in range(2)]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    sueltas, cascadas = core.agrupar_cascadas(fallas)
    assert len(cascadas) == 0
    assert len([f for f in sueltas if f['tipo'] == 'DIFERENCIA ESTILO (FONTSIZE)']) == 2
    print("OK: un cambio de estilo en pocos elementos sigue reportándose suelto, no se fuerza a cascada")


def test_tolerancia_evita_ruido_de_scrollbar():
    """Caso Homepage/Juegos/Longform del reporte real: ancho de página
    difiere ~12-15px por aparición/desaparición de la scrollbar. Con
    tolerancia 0 (original) esto marcaba falla; con tolerancia >=3 (o el
    fix de overflow:hidden) no debería, dentro de rango normal de layout."""
    v1 = [item('div', 'div:nth-child(1)', 0, 0, 1904, 50, class_attr='header', texto='header')]
    v2 = [item('div', 'div:nth-child(1)', 0, 0, 1901, 50, class_attr='header', texto='header')]  # 3px, dentro de tolerancia
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    assert len(fallas) == 0, f"3px de diferencia debería estar dentro de tolerancia, obtuve: {fallas}"

    v1b = [item('div', 'div:nth-child(1)', 0, 0, 1904, 50, class_attr='header', texto='header')]
    v2b = [item('div', 'div:nth-child(1)', 0, 0, 1889, 50, class_attr='header', texto='header')]  # 15px, real (scrollbar)
    fallas_b = core.comparar_estructura_dom(v1b, v2b, umbral_pixeles=3, comparar_estilos=False)
    assert len(fallas_b) == 1, "15px de diferencia real (scrollbar sin fix) debe seguir detectándose para poder aplicar el fix de overflow:hidden"
    print("OK: tolerancia absorbe subpíxeles de layout sin ocultar diferencias reales mayores")


def test_confirmacion_visual_degrada_falsos_positivos():
    """
    Simula el caso 'el DOM dice que cambió pero visualmente es idéntico':
    dos imágenes idénticas -> diferencia visual ~0 -> debe degradar a
    'informativo' aunque el DOM haya detectado un cambio de ALTURA.
    """
    import numpy as np
    img_v1 = np.zeros((200, 200, 3), dtype='uint8')
    img_v2 = img_v1.copy()  # exactamente igual

    falla = core._falla('div.card', 'DIFERENCIA ALTURA (H)', 10, 100, 110,
                          coords_v2={'x': 0, 'y': 0, 'width': 50, 'height': 50},
                          coords_v1={'x': 0, 'y': 0, 'width': 50, 'height': 50},
                          order_index=0)
    fallas = core.confirmar_visualmente(img_v1, img_v2, [falla])
    assert fallas[0].get('degradado_por_visual') is True

    consolidado = core.consolidar_fallas(fallas)
    assert consolidado[0]['gravedad'] == 'informativo', consolidado

    # Control: si las imágenes SÍ difieren en esa región, debe seguir grave.
    img_v2_distinta = img_v1.copy()
    img_v2_distinta[0:50, 0:50] = 255
    falla2 = core._falla('div.card2', 'DIFERENCIA ALTURA (H)', 10, 100, 110,
                           coords_v2={'x': 0, 'y': 0, 'width': 50, 'height': 50},
                           coords_v1={'x': 0, 'y': 0, 'width': 50, 'height': 50},
                           order_index=0)
    fallas2 = core.confirmar_visualmente(img_v1, img_v2_distinta, [falla2])
    consolidado2 = core.consolidar_fallas(fallas2)
    assert consolidado2[0]['gravedad'] == 'grave', consolidado2
    print("OK: confirmación visual degrada falsos positivos y mantiene fallas visualmente reales")


def test_ausente_y_nuevo_siguen_siendo_graves():
    """Control: un elemento realmente ausente (no matchea por fingerprint
    NI por fallback) debe seguir marcándose grave, sin degradar de más."""
    v1 = [item('div', 'div:nth-child(1)', 0, 0, 300, 100, class_attr='promo-especial', texto='Promo única')]
    v2 = []
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    consolidado = core.consolidar_fallas(fallas)
    assert len(consolidado) == 1
    assert consolidado[0]['gravedad'] == 'grave'
    print("OK: un elemento realmente ausente sigue clasificado como grave")


def test_listado_con_noticias_distintas_no_reporta_geometria():
    """
    Caso real (v719, "Listado"/últimas-noticias, mobile): las tarjetas son
    <article class="card"> con el título en un <h2> anidado -> texto propio
    vacío -> fingerprint = solo 'article.card', igual para las 3 tarjetas.
    Entre la captura de V1 y la de V2 el listado (que se actualiza en vivo)
    mostró OTRAS noticias en esos mismos lugares. Antes del fix esto se
    reportaba como que la tarjeta "cambió" de tamaño/posición; en realidad
    son dos noticias distintas y no hay nada que comparar geométricamente.
    """
    v1 = [
        item('article', 'article:nth-child(1)', 0, 0, 300, 120, class_attr='card',
             texto_subtree='Noticia A: se cayó un avión', order_index=0),
        item('article', 'article:nth-child(2)', 0, 120, 300, 120, class_attr='card',
             texto_subtree='Noticia B: sube el dólar', order_index=1),
    ]
    v2 = [
        item('article', 'article:nth-child(1)', 0, 0, 300, 150, class_attr='card',
             texto_subtree='Noticia C: nuevo escandalo politico', order_index=0),
        item('article', 'article:nth-child(2)', 0, 150, 300, 95, class_attr='card',
             texto_subtree='Noticia D: resultado de futbol', order_index=1),
    ]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    assert fallas == [], f"no debería reportar nada, son noticias distintas: {fallas}"
    print("OK: tarjetas de listado con noticias distintas no generan fallas de geometría/estilo")


def test_carrusel_de_imagenes_reordenado_no_reporta_geometria():
    """
    Caso real (Homepage v719 mobile): un carrusel de tarjetas "destacadas"
    (imagen grande + poco/nada de texto propio o anidado) se reordenó entre
    la captura de V1 y la de V2 -> dos tarjetas literalmente intercambiaron
    tamaño (una pasó de 675px a 219px de alto y la otra al revés), y sin
    señal de texto (texto_subtree vacío en ambas) se reportaban como
    cambios de layout reales. La imagen (img_src) es la señal que falta.
    """
    v1 = [
        item('div', 'div:nth-child(38) > div > div', 0, 100, 300, 675,
             img_src='/img/nota-colapinto.jpg', order_index=0),
        item('div', 'div:nth-child(39) > div > div', 0, 775, 300, 219,
             img_src='/img/nota-racing.jpg', order_index=1),
    ]
    # V2: se reordenó el carrusel -> la tarjeta grande ahora es la de Racing
    # (era la chica) y la chica ahora es la de Colapinto (era la grande).
    v2 = [
        item('div', 'div:nth-child(38) > div > div', 0, 100, 300, 219,
             img_src='/img/nota-racing.jpg', order_index=0),
        item('div', 'div:nth-child(39) > div > div', 0, 319, 300, 675,
             img_src='/img/nota-colapinto.jpg', order_index=1),
    ]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    assert fallas == [], f"no debería reportar nada, son tarjetas distintas reordenadas: {fallas}"
    print("OK: carrusel de tarjetas-imagen reordenado no genera fallas de geometría/estilo")


def test_misma_imagen_que_cambia_de_tamano_si_reporta_diferencia_real():
    """Control: si es la MISMA imagen (mismo img_src) y cambia de alto, sigue
    siendo una falla real — el fix no debe volverse ciego a regresiones
    reales solo porque el elemento no tiene texto."""
    v1 = [item('div', 'div:nth-child(1)', 0, 0, 300, 200, img_src='/img/nota-x.jpg', order_index=0)]
    v2 = [item('div', 'div:nth-child(1)', 0, 0, 300, 260, img_src='/img/nota-x.jpg', order_index=0)]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    tipos = [f['tipo'] for f in fallas]
    assert tipos == ['DIFERENCIA ALTURA (H)'], fallas
    print("OK: la misma imagen (mismo img_src) que cambia de alto sigue siendo una falla real")


def test_modulo_de_noticias_con_texto_propio_no_reporta_ausente_nuevo_por_cada_titular():
    """
    Caso real (Homepage v719 mobile, módulo "últimas noticias" embebido,
    reportado por el usuario con captura mostrando los titulares distintos
    resaltados en rojo): a diferencia de las tarjetas de Listado (título
    anidado, texto propio vacío), acá el titular ES el texto propio del
    elemento -> el fingerprint (que incluye texto) ya es distinto de
    entrada entre una noticia y otra, así que NUNCA llegan a compararse
    como "el mismo elemento que cambió" — la vieja queda suelta como
    AUSENTE V2 y la nueva suelta como NUEVO EN V2, aunque ocupen el mismo
    lugar en el módulo. Deben quedar emparejadas por posición dentro del
    mismo padre y descartadas (mismo criterio de contenido distinto).
    """
    v1 = [
        item('a', 'div.modulo-noticias > a:nth-child(1)', 0, 0, 300, 60,
             texto='Un jugador de Racing se lesionó a horas del partido...', order_index=0),
        item('a', 'div.modulo-noticias > a:nth-child(2)', 0, 60, 300, 60,
             texto='George Russell salió en apoyo de Franco Colapinto...', order_index=1),
        item('a', 'div.modulo-noticias > a:nth-child(3)', 0, 120, 300, 60,
             texto='El secretario de Defensa británico dijo que...', order_index=2),
    ]
    # V2: entró 1 noticia nueva arriba (mismo lugar que "Racing", que cayó
    # del feed), las otras 2 son las mismas de siempre -> matchean normal
    # por fingerprint y solo se corren de posición.
    v2 = [
        item('a', 'div.modulo-noticias > a:nth-child(1)', 0, 0, 300, 90,
             texto='Benjamín Vicuña apuntó contra la China Suárez...', order_index=0),
        item('a', 'div.modulo-noticias > a:nth-child(2)', 0, 90, 300, 60,
             texto='George Russell salió en apoyo de Franco Colapinto...', order_index=1),
        item('a', 'div.modulo-noticias > a:nth-child(3)', 0, 150, 300, 60,
             texto='El secretario de Defensa británico dijo que...', order_index=2),
    ]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    tipos = [f['tipo'] for f in fallas]
    assert 'AUSENTE V2' not in tipos and 'NUEVO EN V2' not in tipos, fallas
    print("OK: módulo de noticias con texto propio no genera AUSENTE/NUEVO por cada titular que rotó")


def test_listado_con_desparejo_de_cantidad_no_fuerza_emparejamiento_por_padre():
    """
    Regresión real (v719, commit 332065b): la tercera pasada de
    emparejar_elementos (agrupar leftovers por selector del padre) rompió
    Listado, que ya estaba en 0 graves gracias al fix de
    _identidad_es_debil/_contenido_distinto. Causa: Listado tiene tarjetas
    de identidad DÉBIL (article.card con título anidado, texto propio
    vacío) y el listado se actualiza en vivo, así que V1 y V2 pueden tener
    distinta CANTIDAD de tarjetas bajo el mismo padre (p. ej. entraron 2
    noticias nuevas). Las tarjetas que sobran del emparejamiento por
    fingerprint (pasada 1) quedan en solo_v1/solo_v2 -- ese desparejo de
    cantidad es a propósito fuera de alcance (AUSENTE V2 / NUEVO EN V2).
    Si la tercera pasada las vuelve a emparejar por posición dentro del
    padre, dos tarjetas de noticias completamente distintas terminan
    comparadas geométricamente y, si no hay señal de texto/imagen para
    descartarlas, se reportan como GRAVE de posición/ancho falsos -- que es
    exactamente lo que pasó en producción.
    """
    padre = 'div#fusion-app > div:nth-child(7) > main > div:nth-child(7) > div'
    v1 = [
        item('article', f'{padre} > article:nth-child(1)', 0, 0, 300, 120,
             class_attr='card', texto_subtree='Noticia A: se cayó un avión', order_index=0),
        item('article', f'{padre} > article:nth-child(2)', 0, 120, 300, 120,
             class_attr='card', texto_subtree='Noticia B: sube el dólar', order_index=1),
    ]
    # V2: entraron 2 noticias nuevas arriba del listado (se actualizó en
    # vivo) -> 4 tarjetas en vez de 2, todas bajo el mismo padre exacto, y
    # las 2 que ya estaban (B y A) se corrieron de posición/tamaño (efecto
    # secundario normal de que se sumaron tarjetas arriba, no un bug).
    v2 = [
        item('article', f'{padre} > article:nth-child(1)', 0, 0, 300, 90,
             class_attr='card', texto_subtree='Noticia C: nuevo escandalo politico', order_index=0),
        item('article', f'{padre} > article:nth-child(2)', 0, 90, 300, 140,
             class_attr='card', texto_subtree='Noticia D: resultado de futbol', order_index=1),
        item('article', f'{padre} > article:nth-child(3)', 0, 230, 300, 120,
             class_attr='card', texto_subtree='Noticia A: se cayó un avión', order_index=2),
        item('article', f'{padre} > article:nth-child(4)', 0, 350, 300, 120,
             class_attr='card', texto_subtree='Noticia B: sube el dólar', order_index=3),
    ]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    tipos = [f['tipo'] for f in fallas]
    graves_geometria = [t for t in tipos if t not in ('AUSENTE V2', 'NUEVO EN V2')]
    assert graves_geometria == [], (
        f"no debería forzar comparación geométrica entre tarjetas de identidad "
        f"débil desparejadas en cantidad: {fallas}"
    )
    print("OK: desparejo de cantidad en tarjetas de identidad débil no fuerza comparación geométrica falsa")


def test_misma_tarjeta_con_mismo_contenido_si_reporta_diferencia_real():
    """
    Control: si el contenido (texto de subárbol) es el MISMO en V1 y V2,
    sigue siendo la misma tarjeta -> un cambio real de alto (ej: un bug de
    CSS) debe seguir reportándose como antes."""
    v1 = [item('article', 'article:nth-child(1)', 0, 0, 300, 120, class_attr='card',
                texto_subtree='Noticia A: se cayó un avión', order_index=0)]
    v2 = [item('article', 'article:nth-child(1)', 0, 0, 300, 180, class_attr='card',
                texto_subtree='Noticia A: se cayó un avión', order_index=0)]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    tipos = [f['tipo'] for f in fallas]
    assert tipos == ['DIFERENCIA ALTURA (H)'], fallas
    print("OK: misma noticia (mismo texto real) que cambia de alto sigue siendo una falla real")


def test_ad_slot_contenedor_no_reporta_por_rotacion_normal_de_creatividad():
    """
    Pedido del usuario: en vez de excluir los ad-slots por completo (fix #3/
    histórico), ahora el CONTENEDOR/slot del ad sí se compara -- pero su
    contenido interno (la creatividad, en un <iframe> de otro origen que no
    se puede inspeccionar por CORS) se sigue ignorando vía la señal
    iframe_src: si el iframe de adentro cambió de src (rotó de creativo,
    lo normal en cualquier corrida real, incluso con tamaño distinto), no
    debe reportarse nada.
    """
    v1 = [item('div', 'div.ad-slot-caja', 0, 500, 300, 250, class_attr='ad-slot-caja',
                iframe_src='https://ads.example.com/serve?id=AAA111', order_index=0)]
    v2 = [item('div', 'div.ad-slot-caja', 0, 500, 300, 600, class_attr='ad-slot-caja',
                iframe_src='https://ads.example.com/serve?id=ZZZ999', order_index=0)]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    assert fallas == [], f"la rotación normal de la creatividad del ad no debería reportar nada: {fallas}"
    print("OK: contenedor de ad-slot no reporta cambio de tamaño explicado por rotación normal de creatividad")


def test_ad_slot_contenedor_si_reporta_cambio_de_tamano_con_mismo_creativo():
    """
    Control: si el MISMO iframe (mismo src, no rotó) queda en un contenedor
    de otro tamaño, es un bug real de integración (el slot no está
    reservando el espacio que el creativo necesita) y se debe seguir
    reportando -- a diferencia de antes, cuando el ad-slot se excluía
    completo y esto era invisible para la herramienta.
    """
    v1 = [item('div', 'div.ad-slot-caja', 0, 500, 300, 250, class_attr='ad-slot-caja',
                iframe_src='https://ads.example.com/serve?id=AAA111', order_index=0)]
    v2 = [item('div', 'div.ad-slot-caja', 0, 500, 300, 600, class_attr='ad-slot-caja',
                iframe_src='https://ads.example.com/serve?id=AAA111', order_index=0)]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    tipos = [f['tipo'] for f in fallas]
    assert 'DIFERENCIA ALTURA (H)' in tipos, (
        f"un cambio de tamaño del slot con el MISMO creativo adentro es un bug real "
        f"de integración y debería reportarse: {fallas}"
    )
    print("OK: contenedor de ad-slot con el mismo creativo adentro sigue reportando cambios reales de tamaño")


def test_renderer_interno_del_ad_sigue_excluido():
    """El renderer interno (google_ads_iframe, dfp-ad, aniBox) sigue
    completamente excluido -- ya lo cubre (con contenido ignorado) el
    contenedor/slot que lo envuelve, no aporta nada compararlo aparte."""
    v1 = [
        item('div', 'div.ad-slot-caja', 0, 500, 300, 250, class_attr='ad-slot-caja', order_index=0),
        item('div', 'div.ad-slot-caja > div#google_ads_iframe-1', 10, 510, 280, 230,
             id_attr='google_ads_iframe-1', order_index=1),
    ]
    v2 = [
        item('div', 'div.ad-slot-caja', 0, 500, 300, 250, class_attr='ad-slot-caja', order_index=0),
        item('div', 'div.ad-slot-caja > div#google_ads_iframe-2', 10, 510, 250, 200,
             id_attr='google_ads_iframe-2', order_index=1),
    ]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    assert fallas == [], f"el renderer interno del ad debería seguir excluido: {fallas}"
    print("OK: el renderer interno del ad (google_ads_iframe/dfp-ad/aniBox) sigue excluido de la comparación")


def test_elemento_oculto_fuera_de_pantalla_no_se_compara():
    """
    Caso real: El Doce desktop v721, Deportes y Estadísticas deportes -- un
    elemento posicionado fuera de pantalla por el propio sitio (patrón de
    accesibilidad/UI, ej. un panel de búsqueda colapsado con left:-9999px)
    en ambas versiones, con un tamaño levemente distinto entre V1 y V2.
    Nunca es visible para un usuario real, así que no debería generar
    ninguna falla -- pedido explícito del usuario, mismo criterio que ya
    se aplica a ads/contenido de terceros.
    """
    v1 = [
        item('div', 'div#buscador-oculto', -10004.60, -9999.60, 41.20, 41.20,
             id_attr='buscador-oculto', order_index=0),
    ]
    v2 = [
        item('div', 'div#buscador-oculto', -10001.21, -9996.21, 34.41, 34.41,
             id_attr='buscador-oculto', order_index=0),
    ]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    assert fallas == [], f"un elemento oculto fuera de pantalla en ambas versiones no debería compararse: {fallas}"
    print("OK: elemento oculto fuera de pantalla en ambas versiones no genera fallas")


def test_elemento_fuera_de_pantalla_que_aparece_no_se_reporta_ausente_nuevo():
    """Si el elemento oculto fuera de pantalla solo existe en una versión
    (ej. cambió de fingerprint/selector), tampoco debería reportarse como
    AUSENTE V2 / NUEVO EN V2 -- sigue sin ser visible para nadie."""
    v1 = [
        item('div', 'div#buscador-viejo', -10004.60, -9999.60, 41.20, 41.20,
             id_attr='buscador-viejo', order_index=0),
    ]
    v2 = [
        item('div', 'div#buscador-nuevo', -10001.21, -9996.21, 34.41, 34.41,
             id_attr='buscador-nuevo', order_index=0),
    ]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    assert fallas == [], f"un elemento fuera de pantalla que aparece/desaparece no debería reportarse: {fallas}"
    print("OK: elemento fuera de pantalla que aparece/desaparece entre versiones tampoco se reporta")


def test_elemento_parcialmente_visible_en_el_borde_si_se_compara():
    """Un elemento apenas cortado en el borde (ej. x=-2, width=5: todavía
    asoma 3px dentro de la pantalla) NO debería tratarse como 'fuera de
    pantalla' -- sigue siendo parcialmente visible, a diferencia del patrón
    de ocultamiento total (offsets de miles de píxeles)."""
    v1 = [
        item('div', 'div.borde', -2, 100, 5, 40, class_attr='borde', order_index=0),
    ]
    v2 = [
        item('div', 'div.borde', -2, 100, 20, 40, class_attr='borde', order_index=0),
    ]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    tipos = [f['tipo'] for f in fallas]
    assert 'DIFERENCIA ANCHO (W)' in tipos, f"un elemento apenas cortado en el borde sigue siendo visible y debe compararse: {tipos}"
    print("OK: un elemento apenas cortado en el borde (no oculto del todo) se sigue comparando normalmente")


def test_linea_base_de_ruido_descarta_lo_que_cambia_solo():
    """Un contador que cambia de alto entre dos cargas de V1 es ruido: no debe
    reportarse cuando tambien difiere en V2. Un cambio real (que NO aparece en
    la linea base) debe seguir reportandose."""
    v1 = [
        item('div', 'div.contador', 0, 0, 100, 20, class_attr='contador', order_index=0),
        item('p', 'p.titulo', 0, 50, 100, 30, class_attr='titulo', order_index=1),
    ]
    v1b = [  # segunda carga de V1: el contador cambio solo
        item('div', 'div.contador', 0, 0, 100, 60, class_attr='contador', order_index=0),
        item('p', 'p.titulo', 0, 50, 100, 30, class_attr='titulo', order_index=1),
    ]
    v2 = [  # V2: el contador cambio (ruido) y el titulo cambio de ancho (real)
        item('div', 'div.contador', 0, 0, 100, 60, class_attr='contador', order_index=0),
        item('p', 'p.titulo', 0, 50, 140, 30, class_attr='titulo', order_index=1),
    ]
    ruido = core.claves_de_ruido(core.comparar_estructura_dom(v1, v1b, umbral_pixeles=3, comparar_estilos=False))
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=False)
    filtradas, descartadas = core.filtrar_ruido(fallas, ruido)
    selectores = {f['selector'] for f in filtradas}
    assert descartadas >= 1, "debio descartar al menos el cambio del contador"
    assert 'div.contador' not in selectores, f"el ruido no se filtro: {selectores}"
    assert 'p.titulo' in selectores, f"el cambio real desaparecio: {selectores}"
    print("OK: la linea base descarta el ruido y conserva el cambio real")


def test_linea_base_vacia_no_filtra_nada():
    fallas = [{'selector': 'a', 'tipo': 'X'}]
    filtradas, descartadas = core.filtrar_ruido(fallas, set())
    assert filtradas == fallas and descartadas == 0
    print("OK: sin linea base no se filtra nada")


def test_confirmar_por_reintento_descarta_lo_que_no_se_repite():
    """Una falla que aparece solo en una de las dos corridas (desfase de cache)
    se descarta; la que aparece en ambas (cambio real) se conserva."""
    primera = {('footer > li', 'AUSENTE V2'), ('h1.titulo', 'DIFERENCIA ESTILO (FONT-SIZE)')}
    reintento = [
        {'selector': 'h1.titulo', 'tipo': 'DIFERENCIA ESTILO (FONT-SIZE)'},   # se repite -> real
        {'selector': 'div.otra', 'tipo': 'DIFERENCIA ALTURA (H)'},            # nueva -> no confirmada
    ]
    ok, descartadas = core.confirmar_fallas(reintento, primera)
    assert [f['selector'] for f in ok] == ['h1.titulo'], ok
    assert descartadas == 1
    ok2, d2 = core.confirmar_fallas([], primera)
    assert ok2 == [] and d2 == 0
    print("OK: el reintento conserva lo que se repite y descarta lo que no")



# ---------------------------------------------------------------------
# Actualización de contenido (caso real TN Homepage v749 desktop)
# ---------------------------------------------------------------------
_BLOQUE = 'div#fusion-app > main > div:nth-child(30) > div > div:nth-child(2) > div'


def _listado(notas, y0=1000, alto=64):
    """Arma el DOM de un listado tipo «Últimas noticias»: por nota, un
    wrapper div (sin texto propio), un h2 con el <a> del titular y la hora
    en <time> > <span> (time no se extrae, igual que en el motor)."""
    data, oi = [], 0
    for i, (titulo, hora) in enumerate(notas):
        nth = 'div' if i == 0 else f'div:nth-child({2 * i + 1})'
        base = f'{_BLOQUE} > {nth}'
        y = y0 + i * alto
        sub = f'{hora} {titulo}'
        data.append(item('div', base, 0, y, 300, alto, class_attr='lista-item', order_index=oi, texto_subtree=sub)); oi += 1
        data.append(item('span', f'{base} > time > span', 0, y, 40, 12, class_attr='hora', texto=hora, order_index=oi)); oi += 1
        data.append(item('h2', f'{base} > h2', 0, y + 14, 300, 40, class_attr='titulo', order_index=oi, texto_subtree=titulo)); oi += 1
        data.append(item('a', f'{base} > h2 > a', 0, y + 14, 300, 40, class_attr='link', texto=titulo, order_index=oi)); oi += 1
    return data


def _pipeline(v1, v2):
    fallas = core.comparar_estructura_dom(v1, v2)
    otras, cascadas = core.agrupar_cascadas(fallas)
    otras, cascadas, acts = core.detectar_actualizaciones_contenido(otras, cascadas)
    return core.consolidar_fallas(otras), cascadas, acts


def test_listado_actualizado_es_contenido_no_grave():
    """Entró una nota arriba, el resto bajó un lugar y la última salió.
    Antes: 4 GRAVES + 1 cascada. Ahora: 0 graves y 1 actualización de
    contenido con la cascada adentro."""
    notas_prod = [('Los mensajes de despedida', '15:40'), ('El ingreso de dólares', '15:34'),
                  ('Daniela Christiansson contó', '15:16'), ('Protección de cultivos', '15:15'),
                  ('La FIA le aplicó una multa', '15:09')]
    notas_vnp = [('Adiós a la música hecha con IA', '15:47')] + notas_prod[:4]
    consolidado, cascadas, acts = _pipeline(_listado(notas_prod), _listado(notas_vnp))
    graves = [c for c in consolidado if c['gravedad'] == 'grave']
    assert not graves, graves
    assert not cascadas, cascadas
    assert len(acts) == 1, acts
    a = acts[0]
    assert sorted(f['texto_propio'] for f in a['entraron']) == ['15:47', 'Adiós a la música hecha con IA']
    assert sorted(f['texto_propio'] for f in a['salieron']) == ['15:09', 'La FIA le aplicó una multa']
    assert len(a['cascadas']) == 1 and a['cascadas'][0]['cantidad'] == 8, a['cascadas']
    print("OK: listado actualizado por caché -> 1 actualización de contenido, 0 graves")


def test_titular_faltante_sin_reemplazo_sigue_grave():
    """Si falta un titular y no entró otro en su lugar, puede ser un bug
    real (el componente no lo renderiza): sigue GRAVE."""
    notas = [('Nota uno', '10:00'), ('Nota dos', '09:00')]
    v1 = _listado(notas)
    v2 = [d for d in _listado(notas) if not (d['tag'] == 'a' and d['texto'] == 'Nota dos')]
    consolidado, cascadas, acts = _pipeline(v1, v2)
    assert not acts, acts
    graves = [c for c in consolidado if c['gravedad'] == 'grave']
    assert len(graves) == 1 and graves[0]['fallas'][0]['tipo'] == 'AUSENTE V2', consolidado
    print("OK: titular faltante sin reemplazo sigue siendo GRAVE")


def test_bloque_estructural_faltante_sigue_grave():
    """Si falta el contenedor (componente entero), no es actualización de
    contenido aunque adentro haya titulares y entre otro: sigue GRAVE."""
    v1 = [
        item('div', 'main > div.modulo', 0, 0, 300, 100, class_attr='modulo-destacado', order_index=0),
        item('a', 'main > div.modulo > h2 > a', 0, 10, 300, 40, class_attr='link', texto='Nota vieja', order_index=1),
    ]
    v2 = [
        item('a', 'main > div > h2 > a', 0, 10, 300, 40, class_attr='link', texto='Nota nueva', order_index=0),
    ]
    consolidado, cascadas, acts = _pipeline(v1, v2)
    assert not acts, acts
    assert sum(1 for c in consolidado if c['gravedad'] == 'grave') == 3, consolidado
    print("OK: componente entero faltante sigue siendo GRAVE")


def test_ausente_trae_datos_del_elemento_de_prod():
    """La etiqueta de un AUSENTE tiene que ser la nota de PROD que salió,
    no la que en VNP ocupa ese mismo selector."""
    v1 = [item('a', 'ul > li > a', 0, 0, 100, 20, class_attr='x', texto='Sale', order_index=0)]
    fallas = core.comparar_estructura_dom(v1, [])
    assert fallas[0]['tipo'] == 'AUSENTE V2'
    assert fallas[0]['texto_etiqueta'] == 'Sale' and fallas[0]['tag'] == 'a', fallas[0]
    print("OK: AUSENTE V2 conserva el texto del elemento de PROD")



_LISTA = 'div#fusion-app > main > div:nth-child(7) > div'


def _listado_cards(notas, y0=500, alto=200):
    """Listado tipo /ultimas-noticias/: article > a.card__image (imagen) +
    div > header > h2 > a (titular, 6 niveles bajo la lista). Las notas con
    video llevan además un div.icon__container (sin texto)."""
    data, oi = [], 0
    for i, (titulo, video) in enumerate(notas):
        art = f'{_LISTA} > article' if i == 0 else f'{_LISTA} > article:nth-child({i + 1})'
        y = y0 + i * alto
        data.append(item('article', art, 0, y, 600, alto, class_attr='card', order_index=oi, texto_subtree=titulo)); oi += 1
        data.append(item('a', f'{art} > a', 0, y, 200, 120, class_attr='card__image', order_index=oi,
                         img_src=f'/img/{titulo}.jpg')); oi += 1
        if video:
            data.append(item('div', f'{art} > a > div:nth-child(2)', 10, y + 10, 30, 30,
                             class_attr='icon__container', order_index=oi)); oi += 1
        data.append(item('a', f'{art} > div > header > h2 > a', 220, y, 380, 60, class_attr='link',
                         texto=titulo, order_index=oi)); oi += 1
    return data


def test_listado_ultimas_noticias_4_notas_nuevas():
    """Caso real TN Listado v749: entraron 4 notas arriba y salieron 4
    abajo. Antes: 11 GRAVES. Ahora: 0 graves, 1 actualización."""
    prod = [(f'Nota vieja {i}', i % 2 == 0) for i in range(1, 17)]
    vnp = [(f'Nota nueva {i}', False) for i in range(1, 5)] + prod[:12]
    consolidado, cascadas, acts = _pipeline(_listado_cards(prod), _listado_cards(vnp))
    graves = [c for c in consolidado if c['gravedad'] == 'grave']
    assert not graves, [(g['selector'], [f['tipo'] for f in g['fallas']]) for g in graves]
    assert len(acts) == 1, acts
    titulares_ent = sorted(f['texto_propio'] for f in acts[0]['entraron'] if f['texto_propio'])
    assert titulares_ent == [f'Nota nueva {i}' for i in range(1, 5)], titulares_ent
    print("OK: Listado con 4 notas nuevas -> 1 actualización de contenido, 0 graves")



def test_spinner_no_genera_diferencias():
    """Un spinner/loader que está en una captura y no en la otra (o con otro
    tamaño) no es un cambio de la versión: se excluye."""
    base = [item('h1', 'main > h1', 0, 0, 300, 40, class_attr='titulo', texto='Hola', order_index=0)]
    v1 = base + [
        item('div', 'main > div', 0, 50, 40, 40, class_attr='spinner', order_index=1),
        item('div', 'main > div:nth-child(3)', 0, 100, 600, 400, class_attr='notifications-loader', order_index=2),
        item('span', 'main > span', 0, 60, 24, 24, class_attr='icono', order_index=3),
    ]
    v1[-1]['anim_infinita'] = True
    fallas = core.comparar_estructura_dom(v1, base)
    assert not fallas, fallas
    print("OK: spinners/loaders no generan diferencias")


def test_animacion_infinita_grande_se_sigue_comparando():
    """Algo grande con animación en loop (no es un spinner) sigue
    comparándose como antes. Tampoco se excluyen clases que solo
    contienen la palabra (ej. 'downloads')."""
    v1 = [item('div', 'main > div', 0, 0, 1200, 60, class_attr='ticker', order_index=0),
          item('div', 'main > section', 0, 100, 300, 40, class_attr='downloads', order_index=1)]
    v1[0]['anim_infinita'] = True
    assert not core.elemento_es_spinner(v1[0]) and not core.elemento_es_spinner(v1[1])
    tipos = [f['tipo'] for f in core.comparar_estructura_dom(v1, [])]
    assert tipos.count('AUSENTE V2') == 2, tipos
    print("OK: animación grande y clases parecidas se siguen comparando")



def test_nuevo_sin_identidad_que_se_ve_igual_no_es_grave():
    """Caso real El Trece v749 (Recipe Cuccinare, G4): un
    aspect_ratio__container (sin id ni texto) marcado como «Aparece solo
    en el VNP» sobre una imagen que se ve igual en PROD y VNP. Si la zona
    se ve igual (aunque esté corrida unos px) -> informativo. Si se ve
    distinta, o el elemento tiene texto propio -> sigue GRAVE."""
    import numpy as np
    rng = np.random.default_rng(0)
    img_v1 = rng.integers(0, 255, (400, 400, 3), dtype='uint8')
    img_v2 = np.roll(img_v1, -4, axis=0)  # toda la página subió 4px (cascada chica)
    v2 = [item('div', 'article > a > div', 100, 100, 120, 80, class_attr='aspect_ratio__container', order_index=0)]
    fallas = core.confirmar_visualmente(img_v1, img_v2, core.comparar_estructura_dom([], v2))
    assert core.consolidar_fallas(fallas)[0]['gravedad'] == 'informativo', fallas

    img_v2_distinta = img_v2.copy()
    img_v2_distinta[100:180, 100:220] = 0
    fallas = core.confirmar_visualmente(img_v1, img_v2_distinta, core.comparar_estructura_dom([], v2))
    assert core.consolidar_fallas(fallas)[0]['gravedad'] == 'grave', fallas

    v2_texto = [item('h2', 'article > h2', 100, 100, 120, 80, class_attr='titulo', texto='Nota', order_index=0)]
    fallas = core.confirmar_visualmente(img_v1, img_v2, core.comparar_estructura_dom([], v2_texto))
    assert core.consolidar_fallas(fallas)[0]['gravedad'] == 'grave', fallas
    print("OK: NUEVO/AUSENTE sin identidad que se ve igual pasa a informativo, el resto sigue GRAVE")



def test_notas_corridas_se_marcan_salvo_las_que_cambiaron_diseno():
    """Las notas que solo se corrieron se listan para marcarlas (recuadro
    punteado). Si una además cambió de diseño, no se marca como "solo
    corrida" y su diferencia sigue GRAVE."""
    prod = [('Uno', '1'), ('Dos', '2'), ('Tres', '3'), ('Cuatro', '4'), ('Cinco', '5')]
    vnp = [('Nueva', '0')] + prod[:4]
    v1, v2 = _listado(prod), _listado(vnp)
    _, _, acts = _pipeline(v1, v2)
    assert len(acts[0]['notas_corridas']) == 4, acts[0]['notas_corridas']
    for d in v1:
        if d['tag'] == 'a' and d['texto'] == 'Dos':
            d['styles'] = {'fontSize': '16px'}
    for d in v2:
        if d['tag'] == 'a' and d['texto'] == 'Dos':
            d['styles'] = {'fontSize': '20px'}
    consolidado, _, acts = _pipeline(v1, v2)
    assert len(acts[0]['notas_corridas']) == 3, acts[0]['notas_corridas']
    assert [c['gravedad'] for c in consolidado] == ['grave'], consolidado
    print("OK: notas corridas se marcan, la que cambió de diseño sigue GRAVE")



def _f_contenido(tipo, selector, tag, texto, oi, y=0):
    c = {'x': 0, 'y': y, 'width': 100, 'height': 20}
    f = core._falla(selector, tipo, 'N/A', 'N/A', 'N/A', c, c, oi)
    f.update({'tag': tag, 'texto_propio': texto, 'texto_etiqueta': texto, 'clase': '',
              'img_src': '', 'identidad_debil': False, 'grupo_en_ambas': False})
    return f


def test_mismo_texto_en_otro_lugar_dentro_de_actualizacion():
    """Caso real TN Listado v749: el firmante de una nota que solo se corrió
    quedaba AUSENTE + NUEVO y el NUEVO salía GRAVE. Dentro de un listado
    con actualización confirmada, mismo texto en otro lugar = reubicado.
    Fuera de una actualización, sigue como antes."""
    L = 'main > div > div'
    fallas = [
        _f_contenido('AUSENTE V2', f'{L} > article:nth-child(20) > div > header > h2 > a', 'a', 'Nota vieja', 1),
        _f_contenido('NUEVO EN V2', f'{L} > article > div > header > h2 > a', 'a', 'Nota nueva', 0),
        _f_contenido('AUSENTE V2', f'{L} > article:nth-child(5) > div > footer > div > h3', 'h3', 'Uriel', 2),
        _f_contenido('NUEVO EN V2', f'{L} > article:nth-child(7) > div > footer > div > h3', 'h3', 'Uriel', 3),
    ]
    restantes, _, acts = core.detectar_actualizaciones_contenido(fallas, [])
    assert not restantes, restantes
    assert len(acts) == 1 and len(acts[0]['reubicados']) == 2, acts
    assert [f['texto_propio'] for f in acts[0]['entraron']] == ['Nota nueva']

    solo_reubicado = fallas[2:]
    restantes, _, acts = core.detectar_actualizaciones_contenido(solo_reubicado, [])
    assert not acts and len(restantes) == 2, (acts, restantes)
    print("OK: mismo texto en otro lugar se agrupa solo si hay actualización confirmada")


def test_contenedor_del_bloque_que_crece_y_lo_de_abajo_se_agrupan():
    """Caso real TN Homepage v749 (footer «Últimas noticias»): la nota nueva
    tiene título más largo, los contenedores del bloque crecen 20px y lo de
    abajo baja 20px. Se agrupa en la actualización. Una cascada con otro
    delta (otra causa) sigue aparte."""
    L = 'footer > div:nth-child(2) > div > div:nth-child(2) > ul'
    fallas = [
        _f_contenido('AUSENTE V2', f'{L} > li:nth-child(5) > a > span', 'span', 'Sale', 1),
        _f_contenido('NUEVO EN V2', f'{L} > li > a > span', 'span', 'Entra', 0),
    ]
    alto = {'tipo_cascada': True, 'tipo': 'DIFERENCIA ALTURA (H)', 'delta_y': 20, 'cantidad': 3,
            'selectores': ['footer > div:nth-child(2) > div > div', 'footer > div:nth-child(2) > div',
                           'footer > div:nth-child(2)'], 'primer_selector': 'footer', 'coords_v2': {}}
    abajo = {'tipo_cascada': True, 'tipo': 'DIFERENCIA POSICIÓN (Y)', 'delta_y': 20, 'cantidad': 13,
             'selectores': ['footer > div:nth-child(3)'], 'primer_selector': 'footer > div:nth-child(3)',
             'coords_v2': {}}
    otra = dict(abajo, delta_y=300, selectores=['main > div:nth-child(9)'])
    _, restantes, acts = core.detectar_actualizaciones_contenido(fallas, [alto, abajo, otra])
    assert restantes == [otra], restantes
    assert len(acts[0]['cascadas']) == 2
    # Caso real TN Videos v749: el bloque se ACHICÓ 20px (un <li> de adentro
    # pasó de 2 líneas a 1) y lo de abajo SUBIÓ 20px.
    alto_menos = dict(alto, delta_y=-20, selectores=alto['selectores'] + [f'{L} > li:nth-child(3)'])
    arriba = dict(abajo, delta_y=-20)
    _, restantes, acts = core.detectar_actualizaciones_contenido(fallas, [alto_menos, arriba])
    assert not restantes and len(acts[0]['cascadas']) == 2, restantes
    print("OK: el crecimiento del bloque y lo que bajó por eso se agrupan, otra causa sigue aparte")


def test_margenes_centrados_sin_efecto_no_son_graves():
    """v753 (TN Juegos / El Trece Buenos Chicos): contenedor centrado que
    pasa de margen 308px a 0px a cada lado, sin moverse ni cambiar de
    tamaño. No se ve ningún cambio -> no se reporta."""
    v1 = [item('div', 'main > div', 0, 0, 1000, 500, class_attr='wrap', texto='Juegos',
                styles={'marginLeft': '308px', 'marginRight': '308px'})]
    v2 = [item('div', 'main > div', 0, 0, 1000, 500, class_attr='wrap', texto='Juegos',
                styles={'marginLeft': '0px', 'marginRight': '0px'})]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    assert not any('MARGIN' in f['tipo'] for f in fallas), f"No debería marcar márgenes: {fallas}"
    print("OK: márgenes de un contenedor centrado que no se movió no se reportan")


def test_margen_centrado_que_mueve_el_elemento_sigue_detectandose():
    v1 = [item('div', 'main > div', 300, 0, 400, 500, class_attr='wrap', texto='Juegos',
                styles={'marginLeft': '300px', 'marginRight': '300px'})]
    v2 = [item('div', 'main > div', 0, 0, 1000, 500, class_attr='wrap', texto='Juegos',
                styles={'marginLeft': '0px', 'marginRight': '0px'})]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    assert any('MARGINLEFT' in f['tipo'] for f in fallas), f"Debería marcar el margen: {fallas}"
    print("OK: un cambio de márgenes que sí mueve el bloque se sigue reportando")


def test_mismo_texto_falta_y_aparece_es_informativo():
    """v753 (TN Homepage mobile): el firmante «Eduardo Lazzari» salía como
    «falta» y «aparece» a la vez, GRAVE. Es el mismo elemento."""
    fallas = [
        {'selector': 'main > div:nth-child(6) > h3', 'tipo': 'AUSENTE V2', 'tag': 'h3', 'clase': 'author',
         'texto_propio': 'Eduardo Lazzari', 'order_index': 1, 'coords_v2': {}, 'coords_v1': {}},
        {'selector': 'main > div:nth-child(7) > h3', 'tipo': 'NUEVO EN V2', 'tag': 'h3', 'clase': 'author',
         'texto_propio': 'Eduardo Lazzari', 'order_index': 1, 'coords_v2': {}, 'coords_v1': {}},
        {'selector': 'main > div:nth-child(9) > h3', 'tipo': 'AUSENTE V2', 'tag': 'h3', 'clase': 'author',
         'texto_propio': 'Otro firmante', 'order_index': 2, 'coords_v2': {}, 'coords_v1': {}},
    ]
    core.marcar_reubicados_mismo_texto(fallas)
    cons = {c['selector']: c['gravedad'] for c in core.consolidar_fallas(fallas)}
    assert cons['main > div:nth-child(6) > h3'] == 'informativo', cons
    assert cons['main > div:nth-child(7) > h3'] == 'informativo', cons
    assert cons['main > div:nth-child(9) > h3'] == 'grave', cons
    print("OK: el mismo texto que falta y aparece es informativo, uno que solo falta sigue GRAVE")


def test_elemento_sin_identidad_en_el_mismo_lugar_se_empareja():
    """v753 (TN Homepage mobile): <h3> sin clase ni texto propio cuyo
    selector cambió por un contenedor agregado arriba, pero está en el mismo
    lugar, con el mismo tamaño y el mismo texto adentro. No es una falla."""
    v1 = [item('h3', 'div:nth-child(6) > article > h3', 756, 29572, 120, 24, texto_subtree='Eduardo Lazzari')]
    v2 = [item('h3', 'div:nth-child(7) > article > h3', 756, 29572, 120, 24, texto_subtree='Eduardo Lazzari')]
    fallas = core.comparar_estructura_dom(v1, v2, umbral_pixeles=3, comparar_estilos=True)
    assert fallas == [], f"No debería haber fallas: {fallas}"
    print("OK: elemento sin identidad en el mismo lugar con el mismo texto se empareja")


def test_cotizaciones_que_cambian_son_dato_en_vivo():
    """v753 (TN Homepage desktop): la barra de cotizaciones cambió de valor
    entre capturas. Cada precio no puede salir GRAVE."""
    base = {'coords_v2': {}, 'coords_v1': {}, 'order_index': 1}
    fallas = [
        dict(base, selector='div:nth-child(4) > a:nth-child(5) > span', tipo='AUSENTE V2', tag='span',
             clase='value', texto_propio='$2145.0'),
        dict(base, selector='div:nth-child(5) > a:nth-child(5) > span', tipo='NUEVO EN V2', tag='span',
             clase='value', texto_propio='$2151.5'),
        dict(base, selector='div:nth-child(5) > a:nth-child(6) > span', tipo='NUEVO EN V2', tag='span',
             clase='value', texto_propio='Dólar blue'),
    ]
    core.marcar_reubicados_mismo_texto(fallas)
    cons = {c['selector']: c['gravedad'] for c in core.consolidar_fallas(fallas)}
    assert cons['div:nth-child(4) > a:nth-child(5) > span'] == 'informativo', cons
    assert cons['div:nth-child(5) > a:nth-child(5) > span'] == 'informativo', cons
    assert cons['div:nth-child(5) > a:nth-child(6) > span'] == 'grave', cons
    print("OK: cotizaciones que cambian de valor son informativas, un texto nuevo sigue GRAVE")


def test_url_con_version_respeta_el_fragmento():
    assert core.armar_url_version('https://tn.com.ar/', 753) == 'https://tn.com.ar/?d=753'
    assert core.armar_url_version('https://tn.com.ar/?outputType=amp', 753) == 'https://tn.com.ar/?outputType=amp&d=753'
    assert core.armar_url_version('https://tn.com.ar/#megamenu', 753) == 'https://tn.com.ar/?d=753#megamenu'
    acciones = {'megamenu': {'abrir': '.burger'}}
    assert core.accion_de_url('https://tn.com.ar/?d=753#megamenu', acciones) == {'abrir': '.burger'}
    assert core.accion_de_url('https://tn.com.ar/', acciones) is None
    print("OK: la URL del megamenu arma bien V1 y V2")

if __name__ == '__main__':
    tests = [v for k, v in list(globals().items()) if k.startswith('test_')]
    fallidos = 0
    for t in tests:
        try:
            t()
        except AssertionError as e:
            fallidos += 1
            print(f"FALLÓ: {t.__name__}: {e}")
        except Exception as e:
            fallidos += 1
            print(f"ERROR: {t.__name__}: {e!r}")
    print(f"\n{len(tests) - fallidos}/{len(tests)} tests OK")
    if fallidos:
        raise SystemExit(1)
