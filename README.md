<div align="center">

<h1 style="font-weight: 900;">PICO: Conversational Control of a Service-Oriented IoT Field</h1>

Developed by Gianluca Rigatti and Niccolò Lechthaler for the *Service Design and Engineering* course @UniTN, 2026/2027.

![Python 3.12](https://img.shields.io/badge/Python-3.12-306998?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![Dash|Plotly](https://img.shields.io/badge/Dash|Plotly-0F172A?style=for-the-badge&logo=plotly&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-6D28D9?style=for-the-badge&logo=modelcontextprotocol&logoColor=white)
![MQTT Mosquitto](https://img.shields.io/badge/MQTT%20Mosquitto-3C5280?style=for-the-badge&logo=eclipsemosquitto&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-0B132B?style=for-the-badge&logo=sqlite&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-0EA5E9?style=for-the-badge&logo=docker&logoColor=white)
![Telegram](https://img.shields.io/badge/Telegram-26A5E4?style=for-the-badge&logo=telegram&logoColor=white)

</div>

<div align="center">

<img src="assets/dashboard-overview.png" width="64.9%" alt="Dashboard: the live state of the three zones">
<img src="assets/pico-chat.png" width="32.2%" alt="PICO: a conversation on Telegram, with a chart of the history">
<br>
<img src="assets/dashboard-schedule.png" width="32.2%" alt="Dashboard: the irrigation schedule">
<img src="assets/dashboard-zone.png" width="32.2%" alt="Dashboard: the detail of a zone">
<img src="assets/dashboard-login.png" width="32.2%" alt="Dashboard: the login page">

</div>

## 🌱 About the Project

**PICO** (Personal IoT Conversational Operator) is a Telegram bot, connected to a Large Language Model, that can monitor and interact with an irrigated agricultural field.

For the purpose of this project, the field is simulated as three zones, each with soil moisture, temperature and humidity sensors and a sprinkler. 

PICO works alongside a Dash **web dashboard**, both offering:

- the live state of the field and its history;
- the current weather and the forecast through the OpenWeather API;
- a schedule to suspend or force irrigation for each zone, once or weekly;
- the management of the authorized users, which can be assigned different roles.

Linked Telegram chats are also notified when the schedule changes and when rain starts or stops.

| Role | Can do |
|---|---|
| **Viewer** | Read everything about the field |
| **Operator** | Also add and remove schedule windows |
| **Admin** | Also manage the users and their roles |

> [!TIP]
> **🚀 TL;DR - Run with Docker**
>
> ```bash
> git clone https://github.com/NickLech/SDE_Project.git
> cd SDE_Project
> cp .env.example .env          # then fill it in
> docker compose up -d --build
> ```
>
> Open **http://localhost:8050** in your browser.
> See [Getting Started](#-getting-started) for the accounts, API keys and the settings that `.env` needs.

## 📂 Repository Structure

```text
.
├── 📂 1_ui/                 # Dashboard and Telegram assistant
├── 📂 2_process_centric/    # Process-centric Services
├── 📂 3_business_logic/     # Business logic Services
├── 📂 4_data/               # Data services (SQLite)
├── 📂 5_adapters/           # Adapters to access the field and external services
├── 📂 assets/               # Assets (images, etc.) for README.md
├── 📂 common/               # Code shared by the services
├── 📂 docs/
│   └── 📂 api/              # Exported API specifications
├── 📂 field/                # Simulated field
├── 📄 .env.example
├── 📄 docker-compose.yml
└── 📄 README.md
```

## 🚀 Getting Started

> [!IMPORTANT]
> The intended deplyment scenario is one installation per farmer, which runs its own copy of the system. The dashboard and PICO are designed to be used by multiple users, but they share the same field and the same Telegram bot.

**Requirements:** Git, Docker Engine 25 or later with Compose (for example Docker Desktop), and these free ports:

- **Simulated field:** 1883 (MQTT broker) and 5100 (central node).
- **Services:** 5200, 5300, 5400, 5410, 5420, 5500, 5510, 5520, 5530, 5600, 5700, 5800 and 5900.
- **Dashboard:** 8050.

### 1. Get the code

```bash
git clone https://github.com/NickLech/SDE_Project.git
cd SDE_Project
cp .env.example .env  # holds your deployment settings
```

### 2. Create the external accounts

#### Google Cloud

1. In the [Google Auth Platform](https://console.cloud.google.com/auth/clients), create a project with **External** as audience.
2. In **Clients**, create a client of type **Web application** with this authorized redirect URI: `http://localhost:5200/auth/callback`
3. Copy its ID and secret into `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.

#### Telegram

Send `/newbot` to [@BotFather](https://t.me/BotFather), then copy the token into `TELEGRAM_BOT_TOKEN` and the username, without the `@`, into `TELEGRAM_BOT_USERNAME`. All the users of a field share its bot, but two installations cannot use the same one.

#### OpenWeather

Copy [your key](https://home.openweathermap.org/api_keys) into `OPENWEATHER_API_KEY`. A new key can take some hours to become active.

#### Large Language Model (local or cloud)

Set `LLM_BASE_URL` to any server that speaks the OpenAI protocol, with a model that can call tools. If an API key is needed, set `LLM_API_KEY`. `LLM_MODEL` picks the model. If empty, the first one the server lists is used.

The demo runs Qwen4-35B-A3B on [Basalt](https://github.com/jesdga95/basalt).

### 3. Set the admin and the field

- `ADMIN_EMAIL`: the Google account of the first admin.
- `JWT_SECRET`: a long random string that signs the tokens, for example from `openssl rand -hex 32`.
- `WEATHER_LAT` and `WEATHER_LON`: the position of the field to monitor (used for weather data).

### 4. Start

```bash
docker compose up -d --build
docker compose ps
```

The first build takes several minutes. When the services are `healthy`, open **http://localhost:8050** and sign in as the admin.

### 5. Add your collaborators

In the user menu, open **Users** and add each person's Google account with a role.

> [!NOTE]
> With the default `localhost` addresses, the dashboard can only be used on the computer that runs Docker. To open it to other devices, serve it over HTTPS and change `DASHBOARD_URL`, `IDENTITY_PUBLIC_URL` and `OAUTH_REDIRECT_URI` (also in the Google client). We have not tested this setup.

### 6. Link Telegram

Each user opens the user menu, chooses **Link Telegram** and follows the instructions. From then on PICO answers in that chat, from any device, with that user's permissions. 

> Try "How are the zones?".

### Stop

```bash
docker compose down        # keeps the data
docker compose down -v     # also deletes users, schedule and history
```

## 📖 API Documentation

The REST services are documented with OpenAPI, as live Swagger pages while the system runs and as files in [`docs/api/`](docs/api/). The MQTT interfaces are described with AsyncAPI: open those files in [AsyncAPI Studio](https://studio.asyncapi.com).

| Service | Swagger | Specification |
|---|---|---|
| `field_insight` (process-centric) | [localhost:5800/docs](http://localhost:5800/docs) | [OpenAPI](docs/api/field-insight.yaml) |
| `irrigation_control` (process-centric) | [localhost:5600/docs](http://localhost:5600/docs) | [OpenAPI](docs/api/irrigation-control.yaml) |
| `notification` (process-centric) | [localhost:5900/docs](http://localhost:5900/docs) | [OpenAPI](docs/api/notification.yaml) |
| `command_policy` (business logic) | [localhost:5420/docs](http://localhost:5420/docs) | [OpenAPI](docs/api/command-policy.yaml) |
| `scheduler` (business logic) | [localhost:5400/docs](http://localhost:5400/docs) | [OpenAPI](docs/api/scheduler.yaml) |
| `alert_rules` (business logic) | [localhost:5410/docs](http://localhost:5410/docs) | [OpenAPI](docs/api/alert-rules.yaml) |
| `identity` (data) | [localhost:5200/docs](http://localhost:5200/docs) | [OpenAPI](docs/api/identity.yaml) |
| `schedule` (data) | [localhost:5300/docs](http://localhost:5300/docs) | [OpenAPI](docs/api/schedule.yaml) |
| `history` (data) | [localhost:5700/docs](http://localhost:5700/docs) | [OpenAPI](docs/api/history.yaml) |
| `field_adapter` (adapter) | [localhost:5500/docs](http://localhost:5500/docs) | [OpenAPI](docs/api/field-adapter.yaml), [AsyncAPI](docs/api/field-adapter-mqtt.yaml) |
| `weather_adapter` (adapter) | [localhost:5510/docs](http://localhost:5510/docs) | [OpenAPI](docs/api/weather-adapter.yaml), [AsyncAPI](docs/api/weather-adapter-mqtt.yaml) |
| `telegram_adapter` (adapter) | [localhost:5520/docs](http://localhost:5520/docs) | [OpenAPI](docs/api/telegram-adapter.yaml) |
| `llm_adapter` (adapter) | [localhost:5530/docs](http://localhost:5530/docs) | [OpenAPI](docs/api/llm-adapter.yaml) |
| central node (simulated field) | [localhost:5100/docs](http://localhost:5100/docs) | [OpenAPI](docs/api/central-http.yaml), [AsyncAPI](docs/api/central-mqtt.yaml) |
| zone devices (simulated field) | none | OpenAPI: [temperature](docs/api/temperature.yaml), [humidity](docs/api/humidity.yaml); AsyncAPI: [soil](docs/api/soil.yaml), [sprinkler](docs/api/sprinkler.yaml) |

### MCP tools

The dashboard exposes its functions to PICO as MCP tools at `http://localhost:8050/_mcp`. Each call needs a user token and runs with that user's role. PICO asks for confirmation before calling a tool that changes something.

| Tool | What it does | Role |
|---|---|---|
| `get_field_status` | Live state of the field | any |
| `get_field_history` | What a zone did over a period | any |
| `get_history_chart` | The same, as a picture | any |
| `get_weather` | Current weather of the field or of a city | any |
| `get_weather_forecast` | Forecast, every 3 hours | any |
| `get_irrigation_schedule` | Mode of each zone and planned windows | any |
| `get_current_user` | Who is asking, and their role | any |
| `add_irrigation_window` | Suspend or force irrigation, once or weekly | operator |
| `delete_irrigation_window` | Delete a window | operator |
| `list_users` | Users allowed to sign in | admin |
| `add_user` | Allow a Google account, with a role | admin |
| `update_user` | Change a role or name, or deactivate a user | admin |
| `delete_user` | Remove a user | admin |
