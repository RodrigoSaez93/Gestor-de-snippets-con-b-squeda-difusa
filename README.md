# snip

CLI de snippets de comandos con **búsqueda difusa interactiva**, escrita solo
con la biblioteca estándar de Python (3.10+). No necesita dependencias
externas: el algoritmo de coincidencia difusa, el selector de terminal y el
almacén JSON están implementados en el propio proyecto.

```text
$ snip
snip  ·  búsqueda difusa                                        2 de 3
> gl
──────────────────────────────────────────────────────────────────────
▸ git log --oneline -n {{cantidad:10}}
  Ver los últimos commits  ·  #git  #logs
  docker compose logs -f {{servicio:web}}
  Sigue los logs de un servicio  ·  #docker  #logs
──────────────────────────────────────────────────────────────────────
  git log --oneline -n {{cantidad:10}}
  Ver los últimos commits
  #git  #logs
Escribe para filtrar · ↑↓ mover · Enter elegir · Esc cancelar · Ctrl-U borrar
```

## Puesta en marcha

Requisitos: Python 3.10 o superior en Linux, macOS o WSL.

- **Probar sin instalar** (desde la raíz del repositorio):

  ```bash
  ./snip --help
  ./snip add
  ./snip
  ```

  El lanzador `./snip` añade `src/` al `PYTHONPATH` por ti. Si quieres usarlo
  como `snip` desde cualquier sitio sin instalar nada:

  ```bash
  export PATH="$PWD:$PATH"
  # o bien: alias snip="$PWD/snip"
  ```

- **Instalar como comando** (con `pipx` o `pip`):

  ```bash
  pipx install .
  # o: python3 -m pip install --user .
  ```

  El `pyproject.toml` expone el comando `snip` y también se puede ejecutar con
  `python3 -m snip` después de instalar.

- **Tests**:

  ```bash
  PYTHONPATH=src python3 -m unittest discover -s tests -v
  ```

  Incluyen pruebas de la programación dinámica contra una versión de
  referencia, del almacén, del editor y pruebas de extremo a extremo en una
  PTY real para el selector, los placeholders y el portapapeles.

## Uso

| Orden | Qué hace |
| --- | --- |
| `snip` | Abre el selector interactivo y entrega el snippet elegido (portapapeles o impresión). |
| `snip add` | Abre el editor para crear un snippet con comando, descripción y etiquetas. |
| `snip list` / `snip ls` | Lista los snippets con su id, comando, descripción y etiquetas. |
| `snip edit [id]` | Edita un snippet; sin `id` abre primero el selector. |
| `snip remove <id>` / `snip rm <id>` | Elimina un snippet. El id puede ser un prefijo único. |

Opciones de entrega del comando elegido (van antes del subcomando, o solas si
no hay subcomando):

| Opción | Comportamiento |
| --- | --- |
| *(ninguna)* | **Automático**: copia al portapapeles si encuentra una herramienta; si no, imprime el comando en stdout para `eval`. |
| `-c`, `--copy` | Fuerza el portapapeles. Si no hay herramienta, termina con error y sugiere `--print`. |
| `-p`, `--print`, `--eval` | Imprime **solo** el comando resuelto en stdout. La interfaz y los prompts van a `/dev/tty`; los diagnósticos, a stderr. |

### Ejecutar el comando en la shell actual (`eval`)

```bash
eval "$(snip -p)"
```

El selector y los prompts de placeholders se dibujan en la terminal real
(`/dev/tty`), mientras que stdout solo contiene el comando final. Por eso
`eval` recibe exactamente el comando, sin códigos ANSI ni mensajes. También
puedes definir un alias:

```bash
alias snipx='eval "$(snip -p)"'
```

Sin `-p`, el modo automático imprime el comando si no hay portapapeles
disponible, de modo que `eval "$(snip)"` también funciona en ese caso; aun así,
`-p` es la forma recomendada porque no depende de si hay `xclip`, `wl-copy`,
etc.

### Portapapeles

Se prueban en orden las herramientas disponibles:

- macOS: `pbcopy`.
- Linux/WSL: `wl-copy` (Wayland), `xclip` y `xsel` (X11),
  `termux-clipboard-set` (Termux) y `clip.exe` (WSL).
- Windows nativo: `clip` (el selector interactivo está pensado para
  terminales POSIX; en Windows usa WSL).

Al copiar, la confirmación se escribe en stderr, nunca en stdout. Si ninguna
herramienta funciona, el modo automático imprime el comando para `eval`.

## Placeholders

Dentro de un comando se pueden escribir placeholders:

- `{{nombre}}`: se pide un valor obligatorio.
- `{{nombre:valor por defecto}}`: si se pulsa Enter vacío, se usa el valor por
  defecto.

Los placeholders se piden **uno a uno** después de elegir el snippet y antes
de copiar o imprimir el comando. Si un mismo nombre aparece varias veces, se
pide una sola vez y se sustituye en todas sus apariciones, en el orden de
primera aparición. Un valor vacío sin defecto vuelve a preguntar; `Ctrl-C` o
`Ctrl-D` cancelan sin entregar nada.

Ejemplo:

```bash
docker logs -f {{servicio:web}} --since {{desde:hace 1 hora}}
```

Los valores se insertan **literalmente** (no se escapan para la shell). Si el
valor puede contener espacios o caracteres especiales, pon el placeholder
entre comillas en el comando:

```bash
echo "{{mensaje}}"
grep -n "{{patron}}" {{archivo:README.md}}
```

## Crear y editar con `snip add`

`snip add` crea un fichero temporal, abre el editor y lo interpreta al
guardar. El editor se elige con `SNIP_EDITOR`, `VISUAL` o `EDITOR` (en ese
orden; admite argumentos, por ejemplo `EDITOR="code --wait"`). Si ninguno
está definido, usa el primero disponible entre `nano`, `vim`, `nvim` y `vi`.

El fichero tiene tres secciones:

```text
# --- comando ---
git log --oneline -n {{cantidad:10}}

# --- descripción ---
Ver los últimos commits

# --- etiquetas ---
git, logs
```

- `# --- comando ---` es obligatoria. Todo lo que hay debajo (hasta la
  siguiente cabecera) se guarda tal cual, incluidas varias líneas y las que
  empiezan por `#`. Por eso las cabeceras usan `# --- ... ---` y no corchetes:
  así un comando como `[ -f fichero ]` no se confunde con una sección.
- `# --- descripción ---` es opcional; si ocupa varias líneas se unen en una
  sola frase.
- `# --- etiquetas ---` es opcional; las etiquetas se separan por comas (o
  saltos de línea), se les quita un `#` inicial y se deduplican sin distinguir
  mayúsculas.
- Las líneas comentadas antes de la primera cabecera son instrucciones y se
  ignoran. Las cabeceras también admiten `description`/`tags` y mayúsculas o
  acentos.
- Si el comando queda vacío y no hay descripción ni etiquetas, se entiende que
  cerraste el editor sin escribir nada y no se guarda nada. Si falta el
  comando pero hay otros datos, se muestra el error y, cuando hay terminal, se
  ofrece reabrir el editor.

`snip edit` usa el mismo formato, precargado con el snippet existente.

## Búsqueda difusa

Implementada desde cero en [`src/snip/fuzzy.py`](src/snip/fuzzy.py), con la
explicación completa del algoritmo y de la programación dinámica en sus
comentarios. En resumen:

1. La consulta y los campos se normalizan: minúsculas y sin acentos
   (`configuracion` encuentra `Configuración`).
2. La consulta se divide en tokens por espacios. Todos los tokens son
   obligatorios, pero cada uno puede casar en un campo distinto (comando,
   etiquetas o descripción).
3. Un token casa con un campo si sus caracteres aparecen **en orden** dentro
   del campo, no necesariamente seguidos (subsecuencia). No corrige el orden
   de letras: `gti` no casa con `git`.
4. Entre todas las alineaciones posibles se elige la de mayor puntuación:
   - +10 por carácter casado;
   - +12 si el carácter empieza una palabra (inicio, tras separador o
     mayúscula intermedia tipo `getValue`);
   - +18 extra si es consecutivo al carácter anterior del token;
   - −2 por cada carácter saltado entre dos aciertos;
   - −1 por cada carácter saltado antes del primer acierto.
5. La puntuación de cada campo se pondera (comando 1.0, etiquetas 0.95,
   descripción 0.8); se toma el mejor campo para cada token y se suman los
   tokens. Se ordena de mayor a menor puntuación, conservando el orden
   original en los empates.

La mejor alineación se calcula con programación dinámica en O(m·n) por token
y campo (siendo m la longitud del token y n la del campo): se mantiene el
máximo prefijo de la fila anterior para resolver las transiciones con hueco
sin recorrer todas las posiciones anteriores.

## Selector interactivo

- Escribir: filtra en vivo; ↑/↓ (o `Ctrl-P`/`Ctrl-N`) mueven la selección;
  `RePág`/`AvPág` saltan una pantalla.
- `←`/`→`, `Inicio`/`Fin` (o `Ctrl-A`/`Ctrl-E`) mueven el cursor de la
  consulta; `Retroceso`/`Supr`, `Ctrl-U` (borrar hasta el inicio),
  `Ctrl-K` (borrar hasta el final) y `Ctrl-W` (borrar palabra) editan la
  consulta.
- `Enter` elige; `Esc`, `Ctrl-C` o `Ctrl-D` cancelan (código de salida 130).
- La selección se muestra con vídeo inverso; con `NO_COLOR` o `TERM=dumb` se
  usa el marcador `▸` y no se emiten colores.
- Si hay altura suficiente, se muestra una vista previa del comando,
  descripción y etiquetas del snippet seleccionado.

## Almacenamiento y variables de entorno

Los snippets se guardan en JSON con permisos `0600` y escritura atómica:

- Por defecto: `$XDG_DATA_HOME/snip/snippets.json`, o
  `~/.local/share/snip/snippets.json` si `XDG_DATA_HOME` no está definido.
- `SNIP_FILE=/ruta/snippets.json`: usa exactamente ese fichero.
- `SNIP_DATA_DIR=/ruta/directorio`: usa `/ruta/directorio/snippets.json`.
- `SNIP_EDITOR`, `VISUAL`, `EDITOR`: editor para `snip add` / `snip edit`.
- `NO_COLOR`: desactiva colores y estilos.

Cada snippet tiene un id corto de 6 caracteres hexadecimales; `edit` y
`remove` aceptan cualquier prefijo que identifique a un único snippet.

## Estructura del proyecto

```text
snip                      lanzador ejecutable desde el repositorio
pyproject.toml            empaquetado e instalación del comando `snip`
src/snip/
  cli.py                  argumentos, subcomandos y flujo de entrega
  fuzzy.py                algoritmo difuso y programación dinámica explicados
  selector.py             interfaz interactiva en pantalla alternativa
  terminal.py             /dev/tty, modo raw, parser de teclas, estilos ANSI
  editor.py               plantilla, parseo y apertura del editor
  placeholders.py         parseo y sustitución de {{nombre}} / {{nombre:defecto}}
  clipboard.py            detección de herramientas de portapapeles
  store.py                almacén JSON atómico
  util.py                 anchura de texto Unicode para la interfaz
tests/                    pruebas unitarias y de integración en PTY
```
