# Registro de cambios

> [Read in English](CHANGELOG.md)

Los cambios importantes del paquete de Python `daz3d-mcp` (servidor MCP,
biblioteca de DazScript y skills). El formato sigue
[Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y las versiones
siguen [Versionado Semántico](https://semver.org/lang/es/) como se explica en
[Versiones](README.es.md#versiones).

El plugin puente (`bridge/`) tiene su propia versión en `bridge/src/version.h`,
que se anota abajo cuando cambia.

## [Sin publicar]

### Agregado

- Los README en inglés y español incluyen un [mensaje para copiar y pegar](README.es.md#instalación-con-tu-agente-de-ia) que le pide al agente configurar Daz3D-MCP y comprobar la conexión con Daz Studio.
- Referencias de nodos: `scene_info` da a cada nodo una `ref` (`#<id de elemento>`), una `path` (`Figura/Prenda`, sin huesos), `parent_ref` y `fitted_to_ref`, y lista en `shared_labels` las etiquetas que usa más de un nodo. Toda herramienta que recibe la etiqueta de un nodo acepta también su referencia, que sigue apuntando al nodo aunque se renombre, hasta que se reemplace la escena o se cierre Daz Studio, o su ruta. `node_set` devuelve la referencia y la ruta del nodo.
- Puntos de restauración de escenas, guardados en `~/.daz3d-mcp/checkpoints/`. `scene_checkpoint` conserva una copia completa de la escena abierta, con los cambios sin guardar, y deja la escena, su nombre de archivo, su archivo (contenido y fecha) y su estado sin guardar como estaban; `scene_restore` devuelve uno al archivo de la escena, o a otra ruta (`path`), y lo abre, conservando antes el archivo que reemplaza y los cambios sin guardar para poder deshacer la restauración. Automáticos: `scene_save` conserva la versión que reemplaza, `scene_new` y `scene_open` conservan los cambios que descartan (argumento nuevo `checkpoint` para omitirlo), y `run_script`, `render`, `render_animation` y `render_shots` conservan antes los cambios sin guardar, como mucho una vez cada 10 minutos por escena. `scene_open` devuelve `newer_checkpoint` cuando un punto de restauración tiene trabajo que nunca se guardó en ese archivo, por ejemplo después de que Daz Studio se cerrara de golpe. Si Daz Studio se cierra mientras se hace uno, la siguiente llamada devuelve el archivo guardado a su sitio o lo conserva como punto de restauración `interrupted`. Ajustes `auto_checkpoints`, `checkpoint_minutes`, `keep_checkpoints` y `max_checkpoints_gb`; `daz3d-mcp checkpoints` los lista y los borra.
- Trabajos de render: `render_animation` y `render_shots` corren como un trabajo con identificador (`job_id` en el resultado y en cada mensaje de progreso) guardado en `~/.daz3d-mcp/jobs/` con su estado, las imágenes hechas, el cuadro o plano en curso y un latido. `render_job_status` lo lee desde cualquier cliente y marca como `abandoned` un trabajo cuyo servidor dejó de responder; `render_job_stop` (o `daz3d-mcp jobs --stop`) lo detiene al acabar el cuadro o plano en curso, sin cortar un render de Iray, y la misma llamada con el mismo `out_dir` lo reanuda. Un `render_animation` detenido no hace video y un `render_shots` detenido no reescribe `shots.json`.
- Simulación de tela dForce, para que la ropa caiga sobre una figura acostada, sentada o de rodillas en vez de atravesarla o quedar flotando. `dforce_info` dice si dForce está disponible, los ajustes principales de la simulación y cada prenda con modificador dForce (con `item`: los valores de sus superficies y si la pose memorizada de su figura es la pose cero; `all_settings`: cada ajuste con su etiqueta y opciones). `dforce_setup` agrega, cambia o quita un modificador (`dynamic`, `static`, `dynamic_add_on`, `none`), pone valores en todas las superficies o por etiqueta de superficie, con puntos de partida de tela en `fabric` (seda, algodón, lana, mezclilla, cuero), y cambia Freeze Simulation y Visible in Simulation. `dforce_simulate` corre la simulación y espera a que termine: en el frame actual desde la pose memorizada (`start_pose`: `memorized`, `zero` aunque la pose memorizada sea otra, o `current`), o en el rango de reproducción o un rango de frames; solo algunas prendas (`items`) contra su figura, el resto de su ropa y otros colisionadores (`colliders`), o toda la escena; con calidades predefinidas (`quality`), transición, estabilización, gravedad y cualquier otro ajuste por etiqueta; `freeze_after` congela el resultado. Antes guarda un punto de restauración de la escena abierta. `dforce_clear` borra los resultados de algunas prendas o de toda la escena. Skill nueva `dforce-clothing`. Probado en Daz Studio 6.26 (issue 13): un rango de frames va a su ajuste "Simulation Range", y `start_frame` y `end_frame` lo leen; con `items` la simulación no emite ninguna señal, así que el resultado dice `finished: true` cuando termina sin error (Cancelar sigue fallando con `simulation_failed`); `dforce_clear(items)` borra cada prenda con su propio modificador dForce, porque Daz Studio no tiene una acción para las prendas seleccionadas.
- Medición de uso: el servidor anota cada llamada (herramienta, nombres de argumentos, segundos, código de error y si reintenta una llamada que falló en los últimos 5 minutos; nunca los valores) en `~/.daz3d-mcp/usage/` (ajuste `record_usage`, o `DAZ3D_MCP_RECORD_USAGE=0`). `daz3d-mcp usage` suma llamadas, errores, reintentos y la proporción de `run_script`; `daz3d-mcp catalog` mide el catálogo de herramientas que devuelve `tools/list`.
- Loops de animación para juegos como novelas visuales de Ren'Py. `anim_loop_close` hace que el final de una animación caiga en la pose del inicio y a la misma velocidad, para que un video que se repite sin fin no salte: solo cambia los últimos `blend_frames` (por defecto un segundo, como mucho un tercio del loop) de cada nodo animado o de los `nodes` dados (huesos, cadera, transformación del nodo, diales), hornea los canales que corrige, puede dejar una caminata en el sitio (`in_place`), omite los canales de `keep` e informa las diferencias antes y después (`dry_run` solo las informa). `render_animation` gana `loop="cycle"`, que omite `end_frame` porque repite `start_frame` y rechaza un rango cuyos extremos no coinciden, y `loop="pingpong"`, que reproduce los cuadros hacia adelante y luego hacia atrás; `cameras` renderiza los mismos cuadros desde hasta 12 cámaras, cada una en `<out_dir>/<cámara>/` con su manifiesto y su video, en un solo trabajo que se puede reanudar; `video_format="webm"` hace VP9 (VP8 si ese ffmpeg no tiene VP9), el formato que reproduce Ren'Py; `side_mask` pone la transparencia de los cuadros PNG en una mitad derecha para `Movie(side_mask=True)` de Ren'Py; `video_crf` fija la calidad del video. `anim_keys_get` acepta `at_frames` para leer los valores que Daz interpola en cualquier cuadro. Skill nueva `animation-loops`. Aún no se ha probado en un Daz Studio real.
- Sprites de personajes para novelas visuales: `render_sprites` renderiza a un personaje en cada combinación de `outfits` (ropa, pelo y props que ya están en la escena, que se muestran y ocultan), `poses` (presets de pose y/o rotaciones de huesos, cada una desde la pose inicial o, con `reset`, desde la pose cero, sin moverse de su sitio con `keep_position`) y `expressions` (caras con nombre o personalizadas), o solo las combinaciones de `only`, como PNG desde una cámara encuadrada para todas las poses a la vez (`framing`: `full_body`, `knees_up`, `thighs_up`, `waist_up`, `chest_up`, o `camera` para dejar una cámara como está), así cada sprite tiene el mismo tamaño y lugar. El ancho de la imagen sigue al encuadre si no se da. Los archivos se llaman `<tag> <ropa> <pose> <expresión>.png`, que Ren'Py convierte en imágenes con etiqueta y atributos, y `sprites.json` los lista. `background="transparent"` apaga Draw Dome, Draw Ground y el backdrop durante el lote; `isolate` deja fuera del render otras figuras y props que se ven; `eyes_to_camera` dirige los ojos a la lente. Al terminar devuelve la pose, la cara y la ropa de la figura, el fondo y los nodos aislados como estaban, también si un render falla. Corre como trabajo de render, guarda antes un punto de restauración, se reanuda como las demás herramientas de render y avisa si un sprite sale con fondo opaco. Skill nueva `character-sprites`. Aún no se ha probado en un Daz Studio real.

### Cambiado

- Cada script que una herramienta manda a Daz Studio y que cambia la escena, `run_script` incluido, corre dentro de un bloque de deshacer de Daz Studio llamado `Daz3D-MCP <script>`. Daz Studio solo cuenta la escena como cambiada cuando se acepta un bloque de deshacer, así que hasta ahora los cambios hechos con el MCP dejaban la escena como guardada: `scene_checkpoint` conservaba el archivo guardado en vez del cambio, `scene_new` y `scene_open` borraban la escena sin preguntar, y se saltaban los puntos de restauración automáticos antes de `run_script` y de los renders. Ahora esos cambios son trabajo sin guardar, como si se hicieran a mano, y Edición > Deshacer en Daz Studio quita un script. Las herramientas que trabajan en varios scripts (`anim_import`, `anim_keys_set` con muchos huesos, `anim_preset_apply`, `wearable_refit` con `fix`, `render_shots`, `render_sprites`) dejan varios pasos de deshacer. Los scripts que solo leen la escena (también `wearable_refit` sin `fix` y `dforce_info`), los que la abren, guardan o borran, y los que la cambian solo para un render y la dejan como estaba no usan bloque, así que dejan la escena igual; `render` pone los ajustes de render que conserva (`width`, `height`, `max_samples`, `max_time`, `quality`) en un bloque propio. `wearable_from_mesh` y `wearable_refit` con `convert` marcan la escena como cambiada sin dejar paso de deshacer, porque en Daz Studio 6.26 Rehacer un paso del Transfer Utility crea una figura vacía; `scene_restore` los quita.
- Una etiqueta que comparten varios nodos (dos figuras con la misma camisa) ya no se resuelve al primero: la llamada falla con `ambiguous`, con la referencia, ruta, padre y figura de cada coincidencia en `candidates` y `details.matches`. Los huesos nunca hacen ambigua una etiqueta.
- Mientras corre un trabajo de render, `scene_new`, `scene_open`, `scene_checkpoint` (crear), `scene_restore`, `render`, `render_settings` (cuando cambia algo), `camera_shot`, `render_cull` (ocultar o restaurar) y un segundo trabajo de render fallan con `render_job_running`, así un solo trabajo dirige la cámara y la escena de su lote.
- La skill `daz-basics` lista todas las guías, y las instrucciones del servidor, `rendering`, `dialogue-scenes` y `animation-loops` remiten a `character-sprites`. `render_job_status` y `render_job_stop` también siguen a `render_sprites`.

### Corregido

- `wearable_from_mesh` perdía el tamaño, el giro y el lugar del nodo de la malla: el Transfer Utility trabaja con los puntos propios de la malla, así que una prenda de un FBX en metros que `import_mesh` había corregido a 38 cm salía de 0.4 cm en el origen, y lo mismo pasaba con una malla escalada con `scale` o `height` o movida con `node_set`. En una malla sin esqueleto propio, ahora la transformación del nodo (alrededor de su origen) se pasa antes a los puntos (`transform_applied` en el resultado); no cambia nada si la transformación no se puede quitar, y una malla reflejada se rechaza. Una malla con esqueleto propio (un FBX con rig) recibe un aviso (`warning`). La ropa nueva conserva la etiqueta que tenía la malla.
- Restaurar `render_cull` podía encender nodos de otra escena: su registro guardaba solo identificadores y etiquetas de nodos, y cuando un identificador ya no existía buscaba la etiqueta en la escena abierta, por ejemplo después de abrir otra escena desde la interfaz de Daz Studio. El registro (`~/.daz3d-mcp/cull-active.json`, versión 2) ahora se escribe de forma atómica y queda ligado a la sesión de Daz Studio y al identificador, nombre interno y clase de cada nodo. Restaurar, un nuevo ocultado y `scene_save` solo tocan los nodos que siguen coincidiendo; si ninguno coincide, o Daz Studio se reinició, no cambian nada y mueven el registro a `cull-orphaned.json`, que guarda los últimos 20 (`skipped`, `orphaned`). Los registros de versiones anteriores se siguen restaurando por identificador y etiqueta.
- La identidad de los nodos leía el identificador de elemento con `getElementID()`, que Daz Studio 6 no tiene (tiene la propiedad `elementID`). Todos los identificadores caían en `nombre|etiqueta`, así que nodos con el mismo nombre y etiqueta (las cejas de dos figuras) recibían el mismo identificador en los registros de `render_cull` y en las instantáneas de contenido, y comparar dos envoltorios de script del mismo nodo siempre decía que eran distintos. Ahora los identificadores salen de `elementID` (o de `getElementID()` en versiones anteriores), y un nodo sin identificador es un error en lugar de una suposición.

- En una escena nueva, reanudar `render_animation` o `render_shots` volvía a renderizar todas las imágenes: el primer render hace que Daz Studio agregue su nodo Tonemapper Options, así que los ajustes de render registrados con cada imagen ganaban un bloque de exposición y dejaban de coincidir. Ahora las dos herramientas crean ese nodo antes de leer los ajustes, así que la primera ejecución y las siguientes registran los mismos ajustes.

- `render_animation` repetía cuadros en el video: los MP4, y los GIF a algunas velocidades, terminaban con el último cuadro dos veces, y un MP4 a 30 fps podía repetir otro a la mitad, un tirón visible en los loops. Ahora cada imagen renderizada se muestra exactamente una vez.
- `import_mesh` traía los FBX guardados en metros 100 veces más pequeños cuando Daz Studio no convertía la unidad que indica el archivo, y solo avisaba por debajo de 1 cm. Ahora el tamaño importado se compara con el que describe el archivo, se corrige cuando la unidad del archivo explica la diferencia (`size_corrected` en el resultado) y se avisa en `warnings` cuando no la explica.
- `import_mesh` con `scale` o `height` cambiaba el tamaño de cada objeto en su sitio cuando el archivo trae varios objetos separados, así que se desacomodaban. Ahora sus posiciones se escalan junto con ellos.
- `import_mesh` con `position` ponía todos los objetos separados de un archivo en el mismo punto. Ahora el archivo se mueve completo, con su origen en `position`.

## [1.0.4] - 2026-12-09

### Corregido

- `package_uninstall` podía borrar un archivo que ya estaba en la biblioteca antes del paquete: el registro mezclaba los archivos que la instalación escribió con los idénticos que encontró. Ahora el registro guarda, por archivo, si el paquete lo creó, lo encontró ya presente o lo reemplazó (`overwrite=true`), con su SHA-1. Desinstalar borra solo los archivos creados que nadie cambió, conserva los que ya estaban y los que el usuario editó (`kept_modified`), y restaura la versión anterior de los reemplazados (guardada en `~/.daz3d-mcp/packages/backups/`; si el usuario también editó el archivo, la versión anterior queda a su lado como `<nombre>.dazmcp-original`). Cuando dos paquetes comparten un archivo, el que queda se hace cargo de él, así que el archivo se va con el último. Los registros de versiones anteriores siguen funcionando: los archivos que no escribieron se conservan. Reinstalar ya no sobrescribe un archivo del paquete que el usuario editó salvo con `overwrite=true`.
- `render_animation` y `render_shots` daban por terminado al reanudar cualquier archivo existente, incluso una imagen vacía (0 bytes) o cortada. Ahora cada salida se comprueba (un PNG o JPEG completo) después de renderizarla y se registra en `render-manifest.json` en la carpeta de salida, que se escribe tras cada imagen, junto con la escena guardada (archivo y contenido), la cámara y los ajustes de render con que se hizo; `render_shots` además registra el beat (caras, miradas y plano heredados de los beats anteriores) y el encuadre de la cámara. Al reanudar solo se conservan las imágenes registradas que siguen coincidiendo, y se vuelven a renderizar las que faltan, están rotas o desactualizadas (`redone_broken`, `redone_out_of_date`). Un render que dice terminar bien pero deja un archivo vacío o cortado ahora falla en vez de conservarse. Las imágenes de una versión anterior no están registradas, así que se renderizan una vez más. Los cambios sin guardar en la escena no se pueden detectar: guarda la escena o usa otro `out_dir`.
- `content_search` con `kind` podía devolver una página vacía con `more=true` y el mismo `next_offset` para siempre: la página se detiene tras leer 3.000 cabeceras, pero el cursor solo contaba resultados. Ahora `offset` y `next_offset` cuentan los archivos revisados, así que cada página avanza aunque ninguno coincida. Una página puede volver vacía con `more=true`; pasa `next_offset` hasta que `more` sea false.
- Los errores de Daz Studio perdían sus detalles en el camino al agente: solo llegaban el código y la pista. Ahora los errores de las herramientas los conservan como contenido estructurado (`error.code`, `message`, `hint`, `candidates`, `details`) y en el texto (`Did you mean: ...?` y `Details: {...}`) para los clientes que solo leen texto. Un nodo que no se encuentra (`requireNode`) lista etiquetas parecidas en `candidates`.

## [1.0.3] - 2026-11-16

### Corregido

- `render_settings(exposure=...)` y las propiedades del tone mapper no hacían nada en una escena nueva, que no tiene nodo Tonemapper Options hasta que el panel Render Settings o un render lo crean; ahora el nodo se crea cuando hace falta.
- `eyes_look_at` con `head > 0` sumaba giro de cabeza en cada llamada; ahora la cabeza toma la parte indicada del giro completo, así que repetir la llamada la deja donde estaba.
- `face_expression("angry")` casi no se notaba en Genesis 8.1, que no tiene el dial Brow Squeeze; ahora usa el dial de expresión Angry propio de la figura, con la boca más cerrada.
- `light_set(on=true)` ponía la Illumination de una luz Iray en "Diffuse Only" en vez de "On".

### Cambiado

- El README (inglés y español) muestra el logo del proyecto, un diagrama de arquitectura y una sección de ejemplos con renders hechos con las herramientas: expresiones faciales, iluminación, planos de diálogo y un GIF de animación. Las imágenes están en `docs/images/` y se enlazan con URLs absolutas para que también se vean en PyPI.

## [1.0.2] - 2026-11-16

### Corregido

- `install` y `doctor` encuentran la configuración de Claude Desktop en `%LOCALAPPDATA%\Claude-Data\<carpeta>\claude_desktop_config.json`, donde la guardan las versiones recientes de Windows (la app de Microsoft Store), en vez de `%APPDATA%\Claude`.

## [1.0.1] - 2026-11-16

### Corregido

- `setup` no copiaba el plugin después de que Windows daba el permiso de administrador cuando la carpeta de plugins de Daz Studio ya existía (siempre, en una instalación normal).

## [1.0.0] - 2026-11-16

Primer lanzamiento público: en PyPI (`uvx daz3d-mcp`) con el plugin puente
compilado en el release de GitHub.

### Cambiado

- `setup` pide permiso de administrador a Windows (una ventana de UAC) cuando
  la carpeta de plugins de Daz Studio está protegida, en vez de fallar.
  `--no-elevate` lo desactiva.
- `setup` se detiene con un mensaje claro cuando Daz Studio está abierto y
  dejaría bloqueado el plugin anterior, y cuando el Daz Studio encontrado es la
  4.24, que no tiene plugin compilado.
- El README (inglés y español) está escrito para una primera instalación:
  requisitos, instalación, cómo agregar el servidor a mano en cada cliente,
  actualizar, desinstalar y solución de problemas. Sus enlaces funcionan en PyPI.
- El paquete indica que solo funciona en Windows.

## [0.6.0] - 2026-11-16

### Agregado

- `wearable_refit` repara cualquier prenda de otra generación de Genesis, no
  solo zapatos. Informa `rig` (cuánto de la prenda cuelga de huesos que la
  figura tiene) y `shape` (distancia a la piel con y sin cada forma clon), con
  los problemas `not_converted` y `other_shape`; `fix=true` reconstruye esa
  prenda con la Transfer Utility de Daz y el clon de su generación, y luego
  convierte lo que estaba ajustado a ella (cinturones, cierres, botones).
  Nuevo argumento `convert`.
- `wearable_refit(item=<figura>)` revisa, o con `fix=true` repara, todo lo que
  viste una figura.
- `wearable_refit` informa `below_floor` cuando una suela queda bajo el piso,
  y `feet.*.heel_minus_toe_cm`.
- `daz_dialog` informa `more_dialogs` cuando Daz abre otro diálogo justo
  después de terminar la llamada detenida (el Auto-Fit pregunta una vez por
  cada prenda de un conjunto).

### Corregido

- Las prendas de un conjunto cuyo diálogo de Auto-Fit nadie respondía se
  quedaban con los huesos y la forma de la otra generación (un overol de
  Genesis 9 en Genesis 8 dejaba los brazos abajo y no seguía la pose). Ahora
  se detectan y se reconstruyen.
- Las botas de suela gruesa sin plantilla modelada salían como
  `foot_floating`; un hueco parejo ahora es una nota.
- El encuadre de las cámaras suponía que el cuadro de 36 mm cubre el ancho de
  la imagen; Daz Studio lo reparte en el alto. `render_cull` quitaba cosas a
  los lados de una imagen ancha que sí se veían (las pestañas y los guantes
  de una figura en el borde de un plano de dos), `camera_shot` encuadraba 1.8
  veces más abierto de lo pedido en imágenes 16:9 y `camera_create(frame=...)`
  dejaba espacio de más. Los primeros planos ahora son tan cerrados como dice
  su nombre, y `extreme_close_up` deja la boca dentro de la imagen.
- `wearable_refit` medía los pies contra una prenda ajustada a otra prenda;
  ahora usa la figura que la viste.

## [0.5.1] - 2026-11-15

### Agregado

- `render_settings(exposure=...)` fija el Exposure Value de Iray; el resultado
  informa `exposure` (EV, velocidad de obturación, f-stop, ISO).
- `camera_shot(avoid_walls=true)`: encuentra por sí solo las paredes y otros
  props entre la cara y la cámara (`wall`, `wall_cm`, `pulled_in_cm`).
- `package_inspect` y `package_install` informan `requires`: los productos que
  un paquete necesita y no están instalados.

### Corregido

- `light_create` creaba las luces spot y point con Photometric Mode apagado,
  así que Iray ignoraba sus lúmenes. Ahora se crean como desde el menú Create
  de Daz, y `light_set(power=...)` enciende el modo en una luz anterior.
- Cambiar "Exposure Value" por script no cambiaba el render: Iray usa la
  velocidad de obturación, el f-stop y el ISO. Ahora el valor se convierte en
  velocidad de obturación, y cambiar esos tres mantiene el Exposure Value al día.
- `import_mesh(room=true)` tomaba como suelo la superficie horizontal más
  grande, que en un edificio de techo plano es el techo (el Wild West Saloon se
  hundía 6.9 m). Ahora el suelo es la superficie horizontal más grande que
  tiene algo encima y espacio para estar de pie (entre pisos de tamaño parecido,
  el más bajo), a la altura donde está la mayor parte. El saloon queda ahora
  sobre las tablas de la planta baja.
- `camera_shot` dejaba la cámara fuera o detrás de las paredes de un cuarto
  pequeño si no se daba `max_distance` a mano. Ahora se pone delante de la
  pared con una lente más corta que conserva el encuadre, y avisa por debajo de
  14 mm.
- `package_install` no avisaba cuando un paquete necesita una figura base (p. ej.
  Genesis 8.1 Female), el producto para el que es un paquete de morphs, o un
  paquete de morphs del cuerpo que mueven sus presets (p. ej. Vlad Gens,
  Breastacular).
- `package_inspect` podía fallar en Windows con paquetes que traen un .zip
  dentro, al borrar su carpeta temporal.

## [0.5.0] - 2026-11-15

### Agregado

- Poses en muebles: `prop_surfaces` mide dónde se puede sentar o acostar en una
  silla, sofá o cama, `place_on` pone ahí una figura ya posada y `fit_check`
  avisa de las partes del cuerpo que flotan o atraviesan el mueble; límites de
  articulaciones y puntos de referencia en `figure_info`. Nueva skill
  `furniture-poses`.
- Caras: `face_expression` (expresiones con nombre), `eyes_look_at` y
  `eye_color`. Nueva skill `faces`.
- Escenas de diálogo: `camera_shot` encuadra primeros planos, planos sobre el
  hombro y planos de dos respetando la regla de los 180 grados, y
  `render_shots` renderiza una conversación con una imagen por línea. Nueva
  skill `dialogue-scenes`.
- Diálogos de Daz Studio: `daz_dialog` lee y responde las ventanas emergentes
  que detienen una llamada (`dialog_open`), con reglas predefinidas y manejo de
  avisos de sobrescritura; la llamada continúa una vez respondido el diálogo.
- `render_animation`: renderiza los cuadros de la línea de tiempo con Iray,
  retoma renders a medias y codifica MP4 o GIF con ffmpeg; `render` puede
  renderizar un solo cuadro.
- `render_cull` deja fuera del render lo que la cámara no ve (fuera del
  encuadre, detrás de ella, ropa bajo otra ropa) sin quitar lo que ilumina la
  escena; `render`, `render_shots` y `render_animation` aceptan `cull=true`.
  Nueva skill `render-culling`.
- `wearable_refit` revisa y repara ropa y zapatos ajustados desde otra
  generación de Genesis (G8/G8.1 en G9 y al revés). Nueva skill
  `cross-generation-clothing`.
- Este registro de cambios; la versión del paquete ahora vive solo en
  `pyproject.toml`.

### Corregido

- Herramientas probadas por primera vez contra un Daz Studio 6 real.
- Retargeting de animaciones desde FBX exportados por Daz (orden de rotación,
  diales limitados, transformaciones y colocación del FBX).
- Carga del plugin en Windows con Daz Studio 6.
- `mesh_inspect` e `import_mesh` con escenarios FBX de Blender: los tamaños se
  leen como Daz los va a importar (`bbox_cm`), se da un `suggested_scale`
  cuando el tamaño no es creíble, se dejan fuera los nodos de cámara, luz y
  vacíos, y las superficies transparentes se vuelven vidrio de Iray.
- `eyes_look_at` apunta mejor cerca de los límites de las articulaciones de los
  ojos; `content_load` atiende los diálogos diferidos de Daz antes de
  terminar.
- `render_animation` ya no se cuelga cuando ffmpeg espera entrada de consola.

### Cambiado

- README: marcado como proyecto en etapa temprana y solo para Windows, y
  documentado que Iray necesita una GPU NVIDIA.
- Plugin puente 0.2.0 (manejo de diálogos). Hay que recompilarlo para usar
  `daz_dialog`.

## [0.4.0] - 2026-11-10

### Agregado

- Animación: keyframes (`anim_keys_set`, `anim_keys_get`, `anim_keys_delete`,
  `anim_key_pose`), línea de tiempo, presets incluidos y guardados, importación
  de FBX de Mixamo y BVH en figuras Genesis, cambio de tiempos,
  desplazamientos, contacto de los pies y vistas previas. Nueva skill
  `animation`.

## [0.3.0] - 2026-11-10

### Agregado

- Contenido de terceros: `package_inspect`, `package_install`, `package_list`,
  `package_uninstall`, `mesh_inspect`, `import_mesh`, `wearable_from_mesh` y
  `wearable_adjust`. Nueva skill `third-party-assets`.

## [0.2.0] - 2026-11-10

### Agregado

- Personajes (figuras, morphs, ropa con `wearable_fit`, cabello, poses,
  huesos) y herramientas de render con Iray. Nuevas skills `characters` y
  `rendering`.

## [0.1.0] - 2026-11-10

### Agregado

- Primer servidor MCP, plugin puente, herramientas de escena y los comandos
  `setup`, `install` y `doctor`.

[Sin publicar]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v1.0.4...HEAD
[1.0.4]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v1.0.3...v1.0.4
[1.0.3]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/MictlanLabs/Daz3D-MCP/releases/tag/v1.0.0
[0.6.0]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/MictlanLabs/Daz3D-MCP/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/MictlanLabs/Daz3D-MCP/releases/tag/v0.1.0
