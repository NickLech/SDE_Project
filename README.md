# Conversational Control of a Service Oriented IoT Field

An irrigated field (simulated) that you control from a web dashboard or by writing to a Telegram bot. The services run in 20 Docker containers.

- [Getting started](#getting-started)
- [API documentation](#api-documentation)
- [Report](docs/report/)

## Getting started

### What you need

- Docker with Compose, Docker Engine 25 or later (for example Docker Desktop), and Git.
- Free ports on your computer: 1883, 5100, 5200, 5300, 5400, 5410, 5420, 5500, 5510, 5520, 5530, 5600, 5700, 5800, 5900 and 8050.
- An OpenWeather account. The Google client, the Telegram bot and the language model are optional: see the table.

| To use | Fill in `.env` |
|---|---|
| The dashboard, signing in without Google (testing only) | `JWT_SECRET`, `ADMIN_EMAIL`, `OPENWEATHER_API_KEY`, and `DEV_LOGIN=1` |
| Sign in with Google | also `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` |
| Telegram notifications | also `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME` |
| Questions and commands to the bot, in words | also `LLM_BASE_URL` |

### 1. Get the code and create `.env`

```
git clone https://github.com/NickLech/SDE_Project.git
cd SDE_Project
cp .env.example .env
```

`.env` holds your secrets: Git ignores it, never commit it. Every setting is explained in [`.env.example`](.env.example). Fill in at least:

- `JWT_SECRET`: a long random string, which signs the tokens. Create one with `python -c "import secrets; print(secrets.token_urlsafe(32))"` or `openssl rand -hex 32`.
- `ADMIN_EMAIL`: the email of the first admin. It must be a Google account if you sign in with Google. Nobody else can sign in until this admin adds them.
- `OPENWEATHER_API_KEY`: from [your OpenWeather keys](https://home.openweathermap.org/api_keys). A new key can take some hours to become active.

`WEATHER_LAT` and `WEATHER_LON` place the field; the values of the example work.

### 2. Create the Google client (to sign in with Google)

1. Open the [Google Auth Platform](https://console.cloud.google.com/auth/clients) and create or choose a project. If asked, set it up first: an app name, your email, and **External** as audience.
2. In **Audience**, while the app is in testing, add as **test users** the Google accounts that will sign in, yours included.
3. In **Clients**, create a client of type **Web application** and add this **authorized redirect URI**, exactly as it is:
   ```
   http://localhost:5200/auth/callback
   ```
4. Copy the client ID into `GOOGLE_CLIENT_ID` and the secret into `GOOGLE_CLIENT_SECRET`. Google shows the secret only once.

To skip this step while testing, set `DEV_LOGIN=1`: the login page then also accepts the email of an allowed user, with no password. Never use it on a computer that others can reach.

### 3. Create the Telegram bot

1. In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot` and choose a name and a username.
2. Copy the token into `TELEGRAM_BOT_TOKEN`, and the username, without the `@`, into `TELEGRAM_BOT_USERNAME`.

Use a different bot for each running copy of the project: Telegram gives the messages of a bot to one program at a time.

### 4. Choose the language model (for the bot)

Set `LLM_BASE_URL` to a server that speaks the OpenAI protocol, with a model that can call tools:

- **A server on your computer:** use `host.docker.internal` instead of `localhost`, which inside a container is the container itself. For example, for Ollama with Docker Desktop: `http://host.docker.internal:11434/v1`.
- **A cloud service:** its address, and its key in `LLM_API_KEY`.

`LLM_MODEL` picks the model; if empty, the first one that the server lists is used.

### 5. Start

```
docker compose up -d --build
docker compose ps
```

The first build takes several minutes: the dashboard's image includes a browser of about 550 MB, which draws the charts for Telegram. When the services are `healthy`:

1. Open http://localhost:8050 and sign in with the account of `ADMIN_EMAIL`.
2. Add the other people in the user menu, **Users**, each with a role: viewer, operator or admin.
3. To link Telegram, open the user menu, choose **Link Telegram** and follow the instructions. Then write to the bot, for example "How are the zones?".

After changing `.env`, run `docker compose up -d` again.

### Stop

```
docker compose down        # stops everything and keeps the data
docker compose down -v     # also deletes the users, the schedule and the history
```

### If something does not work

`docker compose logs <service>` shows what a service reports, for example `docker compose logs weather_adapter`.

| What you see | What to check |
|---|---|
| `required variable ... is missing a value` | That setting is empty in `.env` |
| The dashboard shows no data for the zones | `weather_adapter` reports `OpenWeather answered 401`: the key is wrong or not active yet |
| Google says `redirect_uri_mismatch` | The redirect URI of step 2 is not exactly the one registered |
| "This account is not allowed to access the system" | The email is not `ADMIN_EMAIL`, and no admin has added it in **Users** |
| The bot does not answer | `telegram_assistant` and `telegram_adapter`: token missing, or the same bot running elsewhere |
| The bot answers "Assistant unavailable" | The message says why; usually `LLM_BASE_URL` is empty or the server cannot be reached |

## API documentation

Every REST service documents its API with OpenAPI. There are two ways to read it:

- **Live Swagger:** while the stack is running (`docker compose up -d`), open the service's `/docs` link below. You can try the calls there: press **Authorize** and paste a token (see [Tokens](#tokens)).
- **Exported specs:** the files in [`docs/api/`](docs/api/) are the same documentation, exported from the code. You can read them without running anything. The MQTT interfaces are described with AsyncAPI, because Swagger only covers HTTP.

| Service | Layer | Live Swagger | Exported spec |
|---|---|---|---|
| dashboard | UI | none (Dash app; its MCP endpoint is `/_mcp`) | none |
| telegram_assistant | UI | none (no HTTP API: it reads Telegram through telegram_adapter) | none |
| irrigation_control | process-centric | http://localhost:5600/docs | [irrigation-control.yaml](docs/api/irrigation-control.yaml) |
| field_insight | process-centric | http://localhost:5800/docs | [field-insight.yaml](docs/api/field-insight.yaml) |
| notification | process-centric | http://localhost:5900/docs | [notification.yaml](docs/api/notification.yaml) |
| scheduler | business logic | http://localhost:5400/docs | [scheduler.yaml](docs/api/scheduler.yaml) |
| alert_rules | business logic | http://localhost:5410/docs | [alert-rules.yaml](docs/api/alert-rules.yaml) |
| command_policy | business logic | http://localhost:5420/docs | [command-policy.yaml](docs/api/command-policy.yaml) |
| identity | data | http://localhost:5200/docs | [identity.yaml](docs/api/identity.yaml) |
| schedule | data | http://localhost:5300/docs | [schedule.yaml](docs/api/schedule.yaml) |
| history | data | http://localhost:5700/docs | [history.yaml](docs/api/history.yaml) |
| field_adapter | adapter | http://localhost:5500/docs | [field-adapter.yaml](docs/api/field-adapter.yaml), MQTT: [field-adapter-mqtt.yaml](docs/api/field-adapter-mqtt.yaml) |
| weather_adapter | adapter | http://localhost:5510/docs | [weather-adapter.yaml](docs/api/weather-adapter.yaml), MQTT: [weather-adapter-mqtt.yaml](docs/api/weather-adapter-mqtt.yaml) |
| telegram_adapter | adapter | http://localhost:5520/docs | [telegram-adapter.yaml](docs/api/telegram-adapter.yaml) |
| llm_adapter | adapter | http://localhost:5530/docs | [llm-adapter.yaml](docs/api/llm-adapter.yaml) |
| central | field (simulated) | http://localhost:5100/docs | [central-http.yaml](docs/api/central-http.yaml), MQTT: [central-mqtt.yaml](docs/api/central-mqtt.yaml) |
| temperature sensor | field (simulated) | none (only inside the compose network) | [temperature.yaml](docs/api/temperature.yaml) |
| humidity sensor | field (simulated) | none (only inside the compose network) | [humidity.yaml](docs/api/humidity.yaml) |
| soil sensor | field (simulated) | none (MQTT only) | [soil.yaml](docs/api/soil.yaml) (AsyncAPI) |
| sprinkler | field (simulated) | none (MQTT only) | [sprinkler.yaml](docs/api/sprinkler.yaml) (AsyncAPI) |

To view the AsyncAPI files (`*-mqtt.yaml`, `soil.yaml`, `sprinkler.yaml`), paste them into [AsyncAPI Studio](https://studio.asyncapi.com).

### Tokens

Most routes need a JWT in the `Authorization: Bearer <token>` header. `/health` needs none, and neither does central.

- **Service token**, for the routes that only other services call. Create one from the repository root, with the `JWT_SECRET` of your `.env`:
  ```
  JWT_SECRET=... python -m common.tokens <name>
  ```
- **User token**, for the routes called on behalf of a signed-in user, such as irrigation_control, field_insight and the user routes of identity. The dashboard gets one when you sign in. For testing, with `DEV_LOGIN=1` in `.env`, identity also gives one for an allowed email: `POST http://localhost:5200/auth/dev-login` with `{"email": "..."}`.
