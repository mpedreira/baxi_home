# Baxi Home — integración para Home Assistant

Integra tu caldera y termostatos Baxi en Home Assistant mediante la API en la nube de **My Baxi** (Baxi Home app).

> **Fork de [juanrubio/baxi_home](https://github.com/juanrubio/baxi_home)**, que a su vez es fork de [msvisser/remeha_home](https://github.com/msvisser/remeha_home).  
> Adaptado para dispositivos de marca Baxi (misma plataforma BDR Thermea Group).

---

## Requisitos previos

- Tener la caldera y termostatos configurados en la app **[My Baxi](https://play.google.com/store/apps/details?id=com.bdrthermea.application.baxi)** (o **Baxi Home**).
- Disponer de una cuenta activa en dicha app (email + contraseña).
- Si no puedes controlar la caldera desde la app de Baxi, esta integración **no funcionará**.

---

## Dispositivos compatibles

- Calderas Baxi conectadas mediante gateway BSB (p.ej. Baxi Platinum, Luna, Mago...)
- Termostatos Baxi RXM / TXM con conectividad Wi-Fi
- Cualquier dispositivo que aparezca en la app My Baxi / Baxi Home
- También se han reportado compatibilidades con **Remeha**, **De Dietrich** y **Brötje** (mismo grupo BDR Thermea) — usando las credenciales de sus respectivas apps

---

## Funcionalidades

- **Entidades `climate`** por cada zona de calefacción:
  - Modo **Auto** — sigue el programa horario; si cambias la temperatura, la sobreescribe temporalmente hasta el siguiente cambio del programa
  - Modo **Heat** (Manual) — mantiene la temperatura fijada de forma continua
  - Modo **Off** — protección antihelada
  - **3 presets** correspondientes a los 3 programas horarios de la app
- **Sensores** por zona de clima:
  - Temperatura actual de la habitación
  - Setpoint objetivo actual y próximo setpoint del programa
  - Hora del próximo cambio de programa
- **Interruptor** de modo chimenea (`fireplace mode`) por zona
- **Zona de agua caliente sanitaria (ACS)**:
  - Estado y temperatura del agua
- **Sensores de la caldera**:
  - Presión del agua
  - Temperatura exterior (si está disponible)
  - Consumo energético diario (calefacción y ACS)
- **Binary sensors**: demanda de calor activa

---

## Instalación manual

> Esta integración no está disponible en el repositorio oficial de HACS. Instálala manualmente o añadiendo este repositorio como repositorio personalizado en HACS.

### Opción A — HACS (repositorio personalizado)

1. Abre HACS → `⋮` → **Repositorios personalizados**
2. Añade la URL de este repositorio como tipo **Integración**
3. Busca **"Baxi Home"** e instala
4. Reinicia Home Assistant
5. Sigue los pasos de [Configuración](#configuración)

### Opción B — Manual

1. Copia la carpeta `custom_components/baxi_home` dentro del directorio `config/custom_components/` de tu instancia de Home Assistant:
   ```
   config/
   └── custom_components/
       └── baxi_home/        ← copia aquí todo el contenido
           ├── __init__.py
           ├── api.py
           ├── climate.py
           ├── ...
   ```
2. Reinicia Home Assistant
3. Sigue los pasos de [Configuración](#configuración)

---

## Configuración

1. Ve a **Ajustes → Dispositivos y Servicios**
2. Haz clic en **+ Añadir integración**
3. Busca y selecciona **Baxi Home**
4. Introduce el **email** y la **contraseña** que usas en la app My Baxi
5. Haz clic en "Siguiente"
6. Los termostatos y sensores aparecerán automáticamente como entidades en HA

---

## Errores comunes

### `Invalid email address and/or password`
- Verifica que las credenciales son las de la app **My Baxi** (no las de Remeha Home u otra app)
- Prueba a iniciar sesión manualmente en la app para confirmar que la cuenta funciona
- Si tienes activado el doble factor de autenticación en la app, puede que necesites desactivarlo

### `Cannot connect to host api.bdrthermea.net:443 — Timeout while contacting DNS servers`
- Es un problema de **DNS en tu instancia de Home Assistant**, no del plugin
- Solución recomendada: fuerza el uso de DNS públicos en tu contenedor/host  
  - En **Docker Compose**, añade al servicio de HA:
    ```yaml
    dns:
      - 8.8.8.8
      - 8.8.4.4
    ```
  - En **Home Assistant OS**, ve a **Ajustes → Sistema → Red** y configura un DNS manual (p.ej. `8.8.8.8`)
- Este error provoca que la integración aparezca como *no disponible* temporalmente y se recupere sola cuando el DNS vuelve a funcionar

### Los dispositivos aparecen como *no disponibles* al arrancar HA
- Es normal durante los primeros 30–60 segundos mientras se cargan los datos de la API
- Si persiste, revisa los logs en **Ajustes → Sistema → Registros** filtrando por `baxi_home`

### Solo aparece un termostato cuando tengo dos
- Comprueba que ambos están vinculados en la app My Baxi con la misma cuenta
- Cada termostato/zona aparece como una entidad `climate` independiente

### `Failed to perform the action climate/set_temperature`
- La API de Baxi no estaba disponible en ese momento (DNS o corte del servidor)
- Vuelve a intentarlo; el estado se recupera automáticamente en el siguiente ciclo de polling (cada 60 segundos)

### La integración no aparece al buscarla en HA
- Asegúrate de que la carpeta está en `custom_components/baxi_home/` (no en `custom_components/remeha_home/`)
- Comprueba que el archivo `manifest.json` dentro de la carpeta tiene `"domain": "baxi_home"`
- Reinicia Home Assistant completamente (no solo recargar)

---

## Cambios respecto al upstream

Respecto a [juanrubio/baxi_home](https://github.com/juanrubio/baxi_home):

- **Fix `via_device` inválido** — los dispositivos appliance (caldera) se pre-registran en el device registry antes de que las entidades hijo (termostatos) intenten enlazarse a ellos. Esto corrige el error que rompió HA desde la versión 2025.12.
- **Manejo de errores de red en acciones del termostato** — los errores de conexión (DNS timeout, etc.) al cambiar temperatura o modo se convierten en errores amigables en la UI de HA en vez de generar excepciones no controladas.

---

## Créditos

- [juanrubio/baxi_home](https://github.com/juanrubio/baxi_home) — Fork para dispositivos Baxi en el que se basa este repositorio
- [msvisser/remeha_home](https://github.com/msvisser/remeha_home) — Integración original para Remeha Home
- BDR Thermea Group — Baxi, Remeha y De Dietrich comparten la misma plataforma en la nube

---

## Documentación de la API

Ver [documentación de la API](documentation/api.md) para detalles sobre los endpoints utilizados.
