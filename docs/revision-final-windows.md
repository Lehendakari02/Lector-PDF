# Revisión final del programa (versión de Windows)

Fecha: 30/11/2026. Revisado: `main` en el commit `cf32593` (todo lo de oficina,
O.1 a O.11, y Excel en «Rellenar en serie», pull requests 117 a 128). Las Fases 0
a 6 ya tuvieron su revisión y no se han vuelto a revisar a fondo (petición de
Julen). Quedan por mirar cuando se unan: «Guardar como PDF/A» y «Abrir documentos
de Word y otros formatos», que se hacen en sus propios hilos.

## Resumen para Julen

**Lo de oficina está bien construido.** Cada tarea trae sus pruebas, su ayuda
(F1) y cuida lo delicado: el programa nunca ejecuta los programas (JavaScript)
de un PDF, los adjuntos que son programas no se abren nunca, «Preparar para
enviar» nunca toca el original y comprueba la copia antes de darla por buena,
y los números de página se pueden quitar y deshacer sin dejar restos. Probé
«Preparar para enviar» con tu Tema 6: de 6,6 MB a 1,8 MB en 6 segundos, sin
autor ni datos ocultos y con el texto intacto.

Pero al probar **archivos raros, como el tuyo de Word con nombre de PDF**, salen
**tres fallos serios**, los tres nuevos desde el bloque de oficina:

1. **Una foto o una página web con nombre `.pdf` cerraba el programa entero.**
   Pasa, por ejemplo, cuando una web da un error y el navegador guarda la página
   de error como «documento.pdf», o cuando alguien renombra una foto del móvil.
2. **Un PDF con la lista de adjuntos dañada dejaba el programa colgado** para
   siempre al abrirlo (la lista se señalaba a sí misma).
3. **Un PDF descargado a medias que sí se puede leer se rechazaba como
   «dañado»**, cuando antes de poner números de página (O.9) se abría.

Los tres están arreglados en esta revisión, con su prueba automática. Hay además
dos fallos medios y algunos menores, también arreglados (lista abajo).

Y la comparación con Acrobat, Foxit, PDF24, Edge, SumatraPDF y Xodo deja **algunas
cosas habituales que faltan** (vista de dos páginas, recortar páginas, imprimir
varias páginas por hoja…). Como son funciones nuevas, **las decides tú**: están
al final, con mi recomendación.

---

## Cómo se ha revisado

- **Código** de las tareas O.1 a O.11 y Excel: `core/xfa.py`, `core/form_calc.py`,
  `core/my_data.py`, `core/stamps.py`, `core/ocr.py`, `core/prepare_send.py`,
  `core/scanner.py`, `core/page_marks.py`, `core/series.py`, `core/attachments.py`
  y las ventanas de cada una.
- **Archivos difíciles**: 26 archivos hechos a propósito, abiertos en la ventana
  de verdad (no solo en las pruebas de la lógica): Word, foto, PNG y página web
  con nombre `.pdf`; vacío; cortado a la mitad; con basura delante o detrás; con
  el índice interno (xref) roto; con contraseña de abrir y solo de permisos;
  5.000 páginas; página de 5 metros; página de tamaño cero; nombres con «ñ»,
  tildes, comillas y emojis; `.PDF` en mayúsculas; XFA, índice, campos y
  adjuntos que se señalan a sí mismos; contenido y notas dañados; un PDF dentro
  de un zip. Más 6 cortes al azar de la ley del BOE.
- **Excel** con código postal, importes con formato de euros, fechas y fórmulas.
- **Aspecto** de los cuatro modos en pantallas de portátil (1366×768 y 1280×720).
- La batería completa de pruebas automáticas.

---

## Lista priorizada

### Prioridad alta (arreglado)

**A1. Una foto, un PNG o una página web con nombre `.pdf` cerraban el programa.**
`core/document.py`, `core/page_marks.py`. MuPDF mira lo que lleva el archivo y,
aunque se le pida un PDF, abre una imagen o una página web como documento «no
PDF». Desde O.9, al abrir se buscan los números de página (`has_marks`), que
piden a ese documento piezas de PDF que no tiene, y MuPDF se cae llevándose el
programa entero (sin aviso ni recuperación del resto de pestañas).
**Arreglo:** si lo abierto no es un PDF, se dice «no es un PDF» (`NotPdfError`)
sin preguntarle nada más; lo mismo en el ayudante que dibuja las páginas y en
unir, comprimir y preparar. El hilo «Abrir documentos de Word y otros formatos»
añade encima que una imagen con nombre `.pdf` se abra como imagen.

**A2. Un PDF con la lista de adjuntos dañada colgaba el programa.**
`core/attachments.py`, `_leaves`. La lista de adjuntos es un árbol; si una rama
se señala a sí misma dos veces, el programa recorría 2³² ramas (se quedaba
pensando para siempre al abrir el documento, y también al pulsar «Adjuntos»).
**Arreglo:** cada rama se lee una sola vez.

**A3. Un PDF cortado que se puede reparar se rechazaba como «dañado».**
`core/page_marks.py`, `has_marks`. MuPDF repara muchos PDF a medio descargar y
encuentra sus páginas; pero al buscar los números de página una página reparada
da «bad xref», y ese error hacía que todo el documento se rechazase. Antes de O.9
se abría.
**Arreglo:** buscar los números de página nunca impide abrir: si una página no
se puede mirar, se da por hecho que no los tiene.

### Prioridad media (arreglado)

**M1. Rellenar en serie desde Excel perdía el cero de delante de los códigos
postales.** `core/series.py`, `cell_text`. Excel guarda «08001» como el número
8001 con el formato «00000»; salía «8001». Afecta a Álava, Almería, Ávila,
Badajoz, Baleares, Barcelona y Burgos, y a cualquier número con ceros delante.
**Arreglo:** se respeta el formato de ceros de la celda.

**M2. En un portátil, «Imprimir» no se veía en el modo Leer.** La barra de Leer
tenía 17 botones y en una pantalla de 1366 de ancho «Guardar como» e «Imprimir»
quedaban detrás de la flecha. Cuatro botones repetían lo que ya está siempre a
la vista: «Buscar» (el cuadro de arriba a la derecha), «Acercar» y «Alejar» (la
barra de zoom de abajo) e «Ir a página» (el cuadro de página de abajo).
**Arreglo:** esos cuatro salen de la barra (siguen en el menú, en Ctrl+K y con
sus atajos). Ahora la barra entera cabe incluso en 1280 de ancho.

### Prioridad baja (arreglado)

**B1. Los adjuntos sacados del PDF no llevaban la «marca de internet».** Outlook
y los navegadores marcan cada archivo que sale de un correo o de una web
(*Mark of the Web*), y por eso Word y Excel lo abren en «Vista protegida» y
Windows pregunta antes de ejecutar un programa. Ahora «Abrir» y «Guardar…» de
los adjuntos ponen esa marca (solo Windows; en un pendrive que no la admite, no
pasa nada).

**B2. Lista de «programas» de los adjuntos.** Se añaden las imágenes de disco
(`.iso`, `.img`: al abrirlas, sus archivos pierden la marca), las páginas web
guardadas (`.mht`, `.xhtml`), los paquetes de Windows (`.msix`, `.appx`) y
OneNote (`.one`): se guardan, pero no se abren desde el programa.

**B3. Cálculos de formularios:** si un total cambiaba en una página y otro total
no tenía su casilla en ninguna página, el valor de este segundo no se guardaba.
`core/form_calc.py`, `recalculate` (miraba lo cambiado en todo el formulario en
lugar de en ese campo).

**B4. `PLAN.md`:** la tarea 0.8 seguía como «falta tu prueba con el certificado
real», ya hecha el 23/11 (queda solo VALIDe, que está en la lista de pruebas).

### Vistos y que se quedan como están (no son fallos)

- Un número escrito «1.5.2026» en un campo de importe se lee como 152026 (se
  entiende como miles). Es un caso raro y el campo enseña lo que entendió.
- Rellenar en serie desde Excel escribe los importes sin puntos de miles ni «€»
  («1234,50»), aunque la celda los enseñe. Es lo más seguro para los campos de
  importe, que les ponen su propio formato.
- Una fórmula de Excel de un libro que no ha guardado Excel (sin el resultado
  calculado dentro) sale vacía. Los libros guardados con Excel siempre lo llevan.
- El número de «Recibido» se guarda en cada ordenador: dos ordenadores (o la
  portátil y la instalada) llevan cuentas separadas. Lo dice la ayuda.

---

## Lo que falta comparado con otros programas (lo decides tú)

Comparado con Acrobat Reader y Pro, Foxit, PDF24, el visor de Edge y Chrome,
SumatraPDF y Xodo. Lo que **ya tienes y algunos no**: pestañas que vuelven,
buscador sin tildes que respeta la ñ, OCR, modo repaso, enlaces entre documentos,
firma con FNMT y DNIe, varios a la vez, tapar datos de verdad, comparar
versiones, rellenar en serie, preparar para la sede y escanear.

Lo que **casi todos tienen y aquí falta**, de más a menos útil. Ninguna necesita
dependencias nuevas, salvo donde se dice:

| # | Función | Quién la tiene | Para qué | Trabajo |
|---|---------|----------------|----------|---------|
| G1 | **Vista de dos páginas** (como un libro abierto) y página a página | Acrobat, Edge, Sumatra, Foxit, Xodo | Leer temarios y leyes en pantallas anchas | Medio |
| G2 | **Imprimir varias páginas por hoja, en folleto, solo pares o impares, en orden inverso** | Acrobat, Foxit, PDF24 | Imprimir apuntes gastando menos papel | Medio |
| G3 | **Recortar páginas** (quitar márgenes blancos o el borde negro de un escaneo) | Acrobat, Foxit, PDF24 | Leer más grande en pantalla y en tableta | Medio |
| G4 | **Captura de una zona** como imagen (copiar un esquema o una tabla) | Acrobat, Foxit, Xodo | Pegar un esquema en Word o en tus apuntes | Pequeño |
| G5 | **Pestañas: clic derecho** (cerrar las demás, abrir la carpeta, copiar la ruta) y **reabrir la pestaña cerrada** (Ctrl+Mayús+T) | Edge, Chrome, Acrobat, Sumatra | Comodidad del día a día | Pequeño |
| G6 | **Propiedades del documento** (título, autor, versión, tamaño de página, letras, seguridad) y cambiar título y autor | Acrobat, Sumatra, PDF24 | Saber qué es un PDF y por qué no deja hacer algo | Pequeño |
| G7 | **Números de página del propio documento** (i, ii, iii… o «Pág. 5 (vii)») en el cuadro de página | Acrobat, Sumatra, Foxit | Que «página 12» sea la 12 del libro | Pequeño |
| G8 | **Interfaz en inglés** (y, si quieres, catalán, euskera y gallego) | Todos | Que sirva a más gente al publicarlo (winget, AlternativeTo) | Medio |
| G9 | **Corrector ortográfico** en notas y cuadros de texto, con el de Windows | Acrobat, Foxit | Escribir apuntes sin faltas | Medio |
| G10 | **Barras de Anotar y Organizar más cortas** (22 y 17 botones: en un portátil la mitad queda detrás de la flecha; agrupar los menos usados en botones con menú) | (diseño) | Encontrar todo sin deslizar | Medio |
| G11 | **Pasar un PDF a Word editable** | Acrobat Pro, PDF24, Foxit | Editar un documento entero | Grande; necesita una dependencia (`pdf2docx`, licencia GPL, compatible) |
| G12 | **Crear formularios** (añadir campos a un PDF) | Acrobat Pro, Foxit, PDF24 | Hacer tus propias plantillas | Grande (ya propuesto y aplazado el 29/11) |

Mi recomendación: **G1 a G7 ahora** (pequeñas o medias, sin dependencias, muy
esperadas por quien viene de Acrobat o Edge), **G10** también (es lo que más se
nota al abrir el programa), y **G8** antes de publicarlo fuera. G9, G11 y G12
pueden esperar.

---

## Pruebas

Las pruebas que quedan se apuntan en `docs/pruebas-pendientes.md`, en dos partes:
las que puede hacer Claude con tu ordenador y las que necesitan tus manos.
