# Automatizacion mensual del reporte SVA

Aplicacion Python 3.11+ para consultar ODSCBIO, generar un Excel auditable con los
ultimos seis periodos mensuales y enviarlo al destinatario configurado mediante el
canal corporativo SSH/`sendmail`.

La entrega esta segura por defecto: no contiene contrasenas, no acepta claves SSH
desconocidas, no envia correos con `MAIL_ENABLED=false` y no se conecta durante las
pruebas automatizadas.

## Comportamiento mensual

El comando programado se ejecuta una vez durante la primera semana del mes. El dia se
configura con `REPORT_SCHEDULE_DAY` y debe estar entre 1 y 7; el valor recomendado es 3.

La ventana incluye los seis meses cerrados hasta el mes anterior:

| Fecha de corrida | Periodo inicial | Periodo final |
|---|---:|---:|
| 2027-01-03 | 202607 | 202612 |
| 2027-02-03 | 202608 | 202701 |

La SQL conserva la consulta entregada. El filtro fijo se reemplazo por binds Oracle:

```sql
WHERE T.PERIODO BETWEEN :period_start AND :period_end
  AND T.RS_ID NOT IN (10)
```

No se concatena la fecha en la SQL. Cada corrida registra los binds y el SHA-256 de la
consulta en `manifest.json`.

## Flujo operativo

1. `scheduled` comprueba la fecha en `America/Lima`.
2. En el dia configurado crea una corrida programada nueva para los seis meses cerrados
   hasta el mes anterior y consulta ODSCBIO en modo de solo lectura. Nunca reutiliza una
   corrida manual anterior.
3. Guarda todas las filas en `evidencia.sqlite`.
4. Genera `reporte_sva_PERIODO_INICIAL_PERIODO_FINAL.xlsx`.
5. Reabre el XLSX para validar hojas, columnas y recuento.
6. Comprueba los hashes antes de enviar.
7. Construye un mensaje MIME con texto plano y el XLSX adjunto.
8. Se conecta por SSH con `known_hosts` estricto y ejecuta `sendmail -i`.
9. Registra `accepted_by_relay`, `failed` o `uncertain`.

`accepted_by_relay` significa que `sendmail` acepto el mensaje. No confirma entrega al
buzon, lectura, ausencia de cuarentena ni que Outlook no lo clasifique como correo no deseado.

El mensaje incluye una version HTML compatible con Outlook y una version de texto como
respaldo. Los avisos agregados al asunto por el sistema corporativo de seguridad no pueden
retirarse desde esta aplicacion; deben revisarse con Infraestructura y la politica de escaneo.

## Contenido del Excel

El libro replica el formato de entrega acordado:

- `SQL Results`: salida completa de la consulta con una primera columna correlativa. Si
  supera un millon de filas, continua en `SQL Results 2`, `SQL Results 3`, etc.
- `SQL Statement`: consulta aplicada con los periodos reales de la corrida.

`LINEA`, `PERIODO`, `CICLO` y `TARRIF` se conservan como texto. Los importes se guardan
como numeros con dos decimales. Los textos que comienzan con caracteres interpretables
como formulas de Excel se neutralizan.

El asunto usa el mes final de la corrida, por ejemplo:
`Trafico depurado de bscs IX de SVA - Noviembre`.

## Instalacion en Windows

Requisitos:

- Python 3.12 de 64 bits.
- Acceso de red o VPN a ODSCBIO y al servidor SSH corporativo.
- Oracle Instant Client de 64 bits si `ODSCBIO_MODE=thick`.
- Cuenta de servicio con lectura sobre los objetos consultados.
- Paramiko autorizado por la politica corporativa.

En PowerShell:

```powershell
Set-Location -LiteralPath 'D:\Automatizaciones Facturacion\Automatizacion Reporte SVA'
Set-ExecutionPolicy -Scope Process Bypass
& '.\scripts\instalar.ps1'
Copy-Item '.env.example' '.env'
```

El instalador utiliza `requirements.lock` para repetir las versiones validadas. Edite `.env`
localmente. No agregue contrasenas al archivo.

## Configuracion ODSCBIO pendiente

Se necesitan los valores reales de:

```dotenv
ODSCBIO_HOST=
ODSCBIO_PORT=1521
ODSCBIO_SERVICE_NAME=
ODSCBIO_USER=
ODSCBIO_PASSWORD_FILE=secrets/odscbio_password.txt
ODSCBIO_MODE=thick
ODSCBIO_CLIENT_LIB_DIR=C:\oracle\instantclient_23_5
```

`ODSCBIO` se ha tratado como nombre logico de la base. No se inventaron host, servicio,
usuario ni contrasena.

Cree `secrets\odscbio_password.txt` con solamente la contrasena Oracle en una linea.

## Configuracion del correo

Los destinatarios de produccion se configuran como listas separadas por comas:

```dotenv
REPORT_TO=c27826@claro.com.pe,dhiga@claro.com.pe
REPORT_CC=c28171@claro.com.pe
REPORT_BCC=
REPORT_SCHEDULE_DAY=3
```

`REPORT_TO` corresponde a Para, `REPORT_CC` a copia visible y `REPORT_BCC` a copia oculta.
Debe existir al menos una direccion en `REPORT_TO`.

Antes de enviar se deben completar:

```dotenv
MAIL_ENABLED=false
MAIL_FROM=REMITENTE_AUTORIZADO@claro.com.pe
MAIL_FROM_NAME=Reporte mensual SVA
MAIL_TEST_MODE=true
MAIL_TEST_RECIPIENT=CORREO_DE_PRUEBA@claro.com.pe
```

El remitente no se acepta como argumento del comando y nunca se inventa. La activacion
real requiere confirmacion de Infraestructura de que ese remitente esta autorizado.

### Contrasena SSH

Cree `secrets\mail_ssh_password.txt` con solamente la contrasena en una linea. No use
`MAIL_SSH_PASSWORD=` dentro del archivo.

Ejemplo de permisos en Windows, despues de identificar la cuenta real del servicio:

```powershell
icacls '.\secrets\mail_ssh_password.txt' /inheritance:r
icacls '.\secrets\mail_ssh_password.txt' /grant:r 'DOMINIO\CUENTA_SERVICIO:R'
icacls '.\secrets\odscbio_password.txt' /inheritance:r
icacls '.\secrets\odscbio_password.txt' /grant:r 'DOMINIO\CUENTA_SERVICIO:R'
```

No ejecute estos comandos con un nombre de cuenta supuesto.

### Huella SSH

Genere un archivo candidato desde Git Bash:

```bash
mkdir -p secrets
ssh-keyscan -p 22 172.19.30.62 > secrets/mail_ssh_known_hosts.candidate
ssh-keygen -E sha256 -lf secrets/mail_ssh_known_hosts.candidate
```

Compare la huella con la entregada por Infraestructura mediante un canal confiable. Solo
despues de confirmarla:

```bash
mv secrets/mail_ssh_known_hosts.candidate secrets/mail_ssh_known_hosts
```

La aplicacion usa `RejectPolicy`. Si la clave cambia, cancela la conexion. Nunca reemplaza
ni descarga automaticamente `known_hosts`.

## Pruebas y diagnosticos

Las pruebas usan datos sinteticos y adaptadores falsos; no abren Oracle ni SSH:

```powershell
& '.\.venv\Scripts\python.exe' -m unittest discover -s tests -v
```

Comprobar el calculo de periodos:

```powershell
& '.\.venv\Scripts\python.exe' -m sva_report periods --as-of 2026-12-31
```

Probar ODSCBIO sin ejecutar el reporte:

```powershell
& '.\.venv\Scripts\python.exe' -m sva_report diagnose-db
```

Probar SSH y autenticacion sin enviar correo:

```powershell
& '.\.venv\Scripts\python.exe' -m sva_report test-mail-connection
```

Esta prueba requiere temporalmente `MAIL_ENABLED=true`, porque valida la misma configuracion
que se utilizara para enviar. No ejecuta `sendmail`.

## Prueba controlada del correo

Mantenga:

```dotenv
MAIL_ENABLED=true
MAIL_TEST_MODE=true
```

Luego ejecute una sola vez:

```powershell
& '.\.venv\Scripts\python.exe' -m sva_report send-test-email
```

Solo se utiliza `MAIL_TEST_RECIPIENT`. El resultado correcto es `accepted_by_relay`.
Compruebe Outlook, correo no deseado y cuarentena. Conserve fecha, Message-ID y codigo de
salida si Infraestructura debe rastrear el mensaje.

Si una prueba fallo antes de transmitir y quedo registrada como `failed`, corrija primero
la causa y autorice un unico reintento manual:

```powershell
& '.\.venv\Scripts\python.exe' -m sva_report send-test-email --retry-failed
```

## Generacion manual sin correo

```powershell
& '.\.venv\Scripts\python.exe' -m sva_report run --as-of 2026-12-31
```

El comando imprime el `run_id`. Revise `SALIDAS\RUN_ID\manifest.json` y el Excel.

Enviar una corrida aprobada:

```powershell
& '.\.venv\Scripts\python.exe' -m sva_report send --run-id RUN_ID
```

No use `--retry-failed` sin revisar primero la causa. Los estados `uncertain` y
`accepted_by_relay` nunca se reenvian. Un estado `failed` solo permite reintento explicito:

```powershell
& '.\.venv\Scripts\python.exe' -m sva_report send --run-id RUN_ID --retry-failed
```

## Programador de tareas

Configure manualmente una tarea mensual en el dia indicado por `REPORT_SCHEDULE_DAY`, usando
la cuenta de servicio autorizada. Ejemplo: dia 3 a las 08:00.

- Programa: `powershell.exe`
- Argumentos: `-NoProfile -ExecutionPolicy Bypass -File "D:\Automatizaciones H\Reporte SVA\Automatizacion-Reporte-SVA\scripts\lanzar_programado.ps1"`
- Iniciar en: `D:\Automatizaciones H\Reporte SVA\Automatizacion-Reporte-SVA`
- Frecuencia: mensual, dia 3 de todos los meses.
- Si la tarea ya se esta ejecutando: no iniciar una nueva instancia.
- Ejecutar con la red corporativa disponible.

El propio comando devuelve `NOT_SCHEDULE_DAY` sin consultar Oracle si se ejecuta otro dia.
No se registra ninguna tarea durante la instalacion.

## Activacion real

Antes de cambiar a `MAIL_TEST_MODE=false`:

1. Confirmar host, servicio, usuario y permisos de solo lectura en ODSCBIO.
2. Ejecutar `diagnose-db` satisfactoriamente.
3. Generar y revisar manualmente un Excel con datos autorizados.
4. Confirmar el remitente con Infraestructura.
5. Validar la huella SSH por un canal confiable.
6. Ejecutar `test-mail-connection`.
7. Enviar un unico correo con `MAIL_TEST_MODE=true` y verificar su recepcion.
8. Confirmar el limite corporativo de adjuntos; el valor inicial es 10 MiB para todo el MIME.
9. Cambiar `MAIL_TEST_MODE=false` bajo control de cambios.
10. Registrar la tarea con la cuenta de servicio real.

## Auditoria e idempotencia

`SALIDAS\auditoria.sqlite` conserva corridas, eventos y claves de correo. La clave incluye
periodo inicial, periodo final, destinatario, modo prueba/real y version del reporte.

- `accepted_by_relay`: nunca reenviar.
- `processing`: bloquear una segunda ejecucion.
- `uncertain`: revisar manualmente; nunca reenviar automaticamente.
- `failed`: permitir solamente reintento explicito.

El bloqueo `SALIDAS\operacion.lock` evita procesos simultaneos en la misma instalacion. No
es un bloqueo distribuido entre servidores; utilice una unica instalacion operativa.

## Logs y datos sensibles

`LOGS\automatizacion_sva.log` usa JSON y rotacion. Registra etapas, estados, tiempos,
recuentos y Message-ID. No registra contrasenas, cuerpo MIME, Excel, comando completo ni
filas obtenidas de Oracle.

Proteja `SALIDAS`, porque contiene datos extraidos de ODSCBIO. Los hashes detectan cambios
accidentales, pero no sustituyen permisos del sistema operativo ni firma digital.

## Desactivacion y recuperacion

Para detener correos inmediatamente:

```dotenv
MAIL_ENABLED=false
```

La generacion manual del reporte puede continuar. No borre `auditoria.sqlite` para forzar
un reenvio. Si una ejecucion queda en `uncertain`, revise sendmail e Infraestructura usando
fecha, Message-ID y periodo antes de decidir cualquier accion.

## Informacion pendiente

- Host, puerto definitivo, service name, usuario y modo Oracle de ODSCBIO.
- Contrasena Oracle colocada por el responsable en el archivo privado.
- Remitente corporativo autorizado.
- Destinatario de prueba.
- Contrasena SSH y huella oficial del servidor.
- Aprobacion corporativa para Paramiko y el canal SSH/sendmail.
- Limite real de adjuntos y horario operativo definitivo.
- Prueba real controlada de Oracle y correo.

