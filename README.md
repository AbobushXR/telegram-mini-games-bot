# 🎮 Telegram Mini Games Bot

Лабиринт-гонка, гонки улиток и ASCII 3D тоннель — для группы или соло в личке.
Зависимостей нет: чистый Python 3 stdlib, работает на любом бесплатном хостинге.

## Игры

| Команда | Что это |
|---|---|
| `/maze` | 🌀 Лабиринт: до 8 игроков, стрелки ⬆⬇⬅➡, кто первый до ★ — выиграл |
| `/snail` | 🐌 Улитки: жми «👆 ШЛЁП!» быстрее всех, улитка должна дойти до 🏁 |
| `/ascii3d` | 🕹 3D-тоннель символами: уклоняйся от блоков ▓, у каждого 3 ❤️, последний живой побеждает (скорость растёт) |
| `/duo` | 👥 Дуэль 1 на 1 с другом в личке: ссылка-приглашение, игра синхронизируется в обоих чатах, после финиша — «🔄 Реванш» |
| `/games` | меню выбора игры |
| `/stop` | отменить текущую игру в чате |

Как играть в группе: `/games` → выбрать игру → все жмут «✅ Я играю» → кто-то жмёт «▶️ Старт».
В личке те же игры — соло на время/на выживание.

## 1) Создать бота (2 минуты)

1. В Telegram открой **@BotFather** → `/newbot` → имя и username (напр. `MyMiniGamesBot`).
2. Скопируй токен вида `123456:AA...` — это секрет, никому не показывай.
3. Для игры в группе сделай бота **администратором группы** (проще всего), либо:
   `@BotFather` → `/setprivacy` → выбери бота → **Disable** — тогда бот увидит команды всех участников.

## 2) Запуск — выбирай вариант

### Вариант A: Render.com (бесплатно, 5 минут)
> Бесплатный веб-сервис «засыпает» после 15 мин без запросов — поэтому ниже есть пинг.

1. Залей эту папку на GitHub (создай репозиторий, загрузь файлы).
2. На [render.com](https://render.com) → **New + → Web Service** → выбери репозиторий.
3. Render сам подхватит `render.yaml` из папки. В **Environment** добавь:
   `BOT_TOKEN` = токен от BotFather.
4. Deploy. Получишь адрес `https://....onrender.com`.
5. **Пинг от сна:** на [uptimerobot.com](https://uptimerobot.com) (free) или [cron-job.org](https://cron-job.org)
   создай проверку `https://ТВОЙ.onrender.com` каждые 5 минут — бот не будет засыпать.

### Вариант B: телефон / свой ПК / VPS (бесплатно, без GitHub)
```bash
cd TelegramMiniGamesBot
export BOT_TOKEN="ТОКЕН_ОТ_BOTFATHER"
python3 bot.py
```
На телефоне в MargyCode/Linux или Termux так же. На VPS можно завернуть в `tmux`/`nohup python3 bot.py &`.

### Вариант C: Docker
```bash
docker build -t minigames-bot .
docker run -d -e BOT_TOKEN="ТОКЕН" --restart unless-stopped minigames-bot
```
Годится для Railway, Fly.io, Koyeb, любого VPS.

### Вариант D: Oracle Cloud Always Free (по-настоящему бесплатный 24/7)
Создай ARM-минимум VM (Always Free), потом:
```bash
sudo apt update && sudo apt install -y python3 git
git clone ТВОЙ_РЕПОЗИТОРИЙ mini && cd mini
BOT_TOKEN="ТОКЕН" nohup python3 bot.py > bot.log 2>&1 &
```

## ⚠️ Важные мелочи

- **Один токен = один запущенный бот.** Две копии одновременно → ошибки 409.
- Токен положил в GitHub публично = ключ угнан: перевыпусти через BotFather `/revoke`.
- Telegram лимитит правки сообщений (~1/сек на чат) — в боте это уже учтено.

## Файлы

- `bot.py` — весь бот (stdlib only)
- `render.yaml`, `Dockerfile`, `Procfile` — готовые конфиги хостинга
- `test_logic.py` — тесты логики без Telegram: `python3 test_logic.py`
