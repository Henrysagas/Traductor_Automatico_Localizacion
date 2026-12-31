# Traductor automático de localización

Herramienta independiente para realizar una primera traducción automática de archivos de juegos y programas. Conserva claves, etiquetas HTML/Unity, variables, marcadores, saltos escritos como `\\n` o `/n` y la estructura de subcarpetas.

## Uso sencillo en Windows

1. Instala Python 3 si el equipo todavía no lo tiene.
2. Abre `ABRIR-TRADUCTOR.cmd`.
3. Selecciona una carpeta de origen y otra carpeta distinta de salida.
4. Indica los códigos de idioma. Ejemplos: `auto`, `en`, `es`, `fr`, `de`, `pt`, `it`, `ja`, `ko`, `zh-CN`.
5. Acepta el aviso de privacidad y pulsa **TRADUCIR**.

La herramienta utiliza Google Translate mediante Internet. Solo debes emplearla con textos que puedas enviar a ese servicio. No uses archivos con información privada o confidencial.

## Formatos compatibles

- `clave=texto`: `.txt`, `.ini`, `.cfg`, `.loc` y `.lang`. Traduce únicamente el valor y conserva la clave.
- JSON: traduce valores de texto y conserva las propiedades.
- CSV/TSV: conserva la cabecera y, por defecto, la primera columna como identificador. Las comas dentro de una celda entrecomillada no se interpretan como columnas nuevas.
- CSV de Mount & Blade: Warband: detecta automáticamente las filas `clave|texto` y traduce el texto desde la primera fila.
- Texto plano: traduce las líneas completas.

Los archivos se guardan en UTF-8. La carpeta original nunca se modifica. Por defecto se omiten los archivos que ya existen en la salida, lo que permite continuar un trabajo interrumpido.

## Mount & Blade: Warband

Selecciona como origen la carpeta que contiene los CSV del idioma original, por ejemplo `Modules\Native\languages\en` o `new_language` si los has exportado desde el juego. Elige una carpeta de salida distinta e indica `es` como idioma de destino.

Los CSV conservan sus nombres, claves, variables como `{playername}`, las expresiones condicionales completas y los saltos `^` o `^^`. Copia los archivos del módulo a `Modules\<mod>\languages\es`. Los archivos de interfaz general del juego van en `languages\es` dentro de la carpeta principal de Warband.

## Glosario

Edita `glosario.csv` con una hoja de cálculo o un editor de texto:

```csv
source,target,case_sensitive
Face,Notoriedad,true
Steam Workshop,Steam Workshop,true
```

Los términos más largos se procesan primero. `case_sensitive` acepta `true` o `false`.

## Uso desde consola

```powershell
python traductor.py "C:\TextosOriginales" "C:\TextosTraducidos" --from en --to es --glossary glosario.csv --accept-online-translation
```

Opciones útiles:

- `--overwrite`: sobrescribe resultados existentes.
- `--no-recursive`: ignora subcarpetas.
- `--translate-first-column`: traduce también la primera columna de CSV/TSV.
- `--delay 0.2`: aumenta la pausa entre peticiones.

## Límites importantes

Es una primera pasada automática, no sustituye la revisión humana. Los juegos pueden usar formatos o reglas especiales; prueba siempre los resultados en una copia. El endpoint público puede imponer límites o cambiar sin previo aviso.
