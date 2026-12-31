"""La Presa Web: navegación interactiva del catálogo de guías de Kelonio.

Entradas:
- Mención directa al bot en un canal: @La Presa Web
- Comando de aplicación: /presa

Las dos entradas usan la misma conexión Gateway y el mismo sistema de paneles.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Coroutine

import aiohttp
import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from catalog import (
    DEFAULT_CATALOG_SOURCE,
    DEFAULT_RAW_BASE,
    DEFAULT_SITE_BASE,
    all_device_guides,
    asset_url,
    error_guides,
    guide_url,
    localized,
)

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("la_presa_web")

PINK = discord.Colour(0xE85AA8)
PAGE_SIZE = 25
VIEW_TIMEOUT_SECONDS = 15 * 60
DEVICE_ORDER = ["switch", "3ds", "ndsi", "wii", "wii-mini", "wiiu", "vwii", "sd"]
# Discord solo admite emojis (Unicode o emojis personalizados del servidor)
# dentro de las opciones de un menú desplegable; no admite imágenes remotas.
# Los IDs de los emojis personalizados se configuran como variables de entorno
# en Render. Si una variable está vacía, la opción se muestra sin emoji.
DEVICE_EMOJI_NAMES = {
    "switch": "kelonio_switch",
    "3ds": "kelonio_3ds",
    "ndsi": "kelonio_ndsi",
    "wii": "kelonio_wii",
    "wii-mini": "kelonio_wii_mini",
    "wiiu": "kelonio_wiiu",
    "vwii": "kelonio_vwii",
    "sd": "kelonio_sd",
}


def device_emoji(device_id: str) -> discord.PartialEmoji | None:
    """Construye el emoji personalizado correspondiente al dispositivo."""
    env_key = f"DEVICE_EMOJI_{device_id.upper().replace('-', '_')}"
    raw_id = os.getenv(env_key, "").strip()
    if not raw_id:
        return None
    if not raw_id.isdecimal():
        log.warning("%s debe contener solo el ID numérico del emoji; se omitirá", env_key)
        return None
    emoji_name = DEVICE_EMOJI_NAMES.get(device_id)
    if not emoji_name:
        return None
    try:
        return discord.PartialEmoji(name=emoji_name, id=int(raw_id))
    except (TypeError, ValueError):
        log.warning("No se pudo interpretar el ID de emoji configurado en %s", env_key)
        return None
LOCALE_MAP = {"es": "es", "en": "en", "fr": "fr", "de": "de", "it": "it", "pt": "pt", "ja": "ja", "ko": "ko"}
CONTROL_TEXTS = {
    "select_device": {
        "es": "Selecciona una consola o dispositivo…", "en": "Choose a console or device…",
        "fr": "Choisis une console ou un appareil…", "de": "Konsole oder Gerät auswählen…",
        "it": "Seleziona una console o un dispositivo…", "pt": "Seleciona uma consola ou dispositivo…",
        "ja": "ゲーム機またはデバイスを選択…", "ko": "콘솔 또는 기기 선택…",
    },
    "select_category": {
        "es": "Selecciona el tipo de ayuda…", "en": "Choose the type of help…",
        "fr": "Choisis le type d’aide…", "de": "Art der Hilfe auswählen…",
        "it": "Seleziona il tipo di assistenza…", "pt": "Seleciona o tipo de ajuda…",
        "ja": "必要なヘルプの種類を選択…", "ko": "도움말 유형 선택…",
    },
    "select_guide": {
        "es": "Selecciona la guía que quieres abrir…", "en": "Choose the guide to open…",
        "fr": "Choisis le guide à ouvrir…", "de": "Anleitung zum Öffnen auswählen…",
        "it": "Seleziona la guida da aprire…", "pt": "Seleciona o guia que pretendes abrir…",
        "ja": "開きたいガイドを選択…", "ko": "열 안내서 선택…",
    },
    "devices": {"es": "← Dispositivos", "en": "← Devices", "fr": "← Appareils", "de": "← Geräte", "it": "← Dispositivi", "pt": "← Dispositivos", "ja": "← デバイス", "ko": "← 기기"},
    "categories": {"es": "← Categorías", "en": "← Categories", "fr": "← Catégories", "de": "← Kategorien", "it": "← Categorie", "pt": "← Categorias", "ja": "← カテゴリー", "ko": "← 카테고리"},
    "results": {"es": "← Resultados", "en": "← Results", "fr": "← Résultats", "de": "← Ergebnisse", "it": "← Risultati", "pt": "← Resultados", "ja": "← 結果", "ko": "← 결과"},
    "home": {"es": "Inicio", "en": "Home", "fr": "Accueil", "de": "Start", "it": "Inizio", "pt": "Início", "ja": "ホーム", "ko": "홈"},
    "previous": {"es": "Anterior", "en": "Previous", "fr": "Précédent", "de": "Zurück", "it": "Precedente", "pt": "Anterior", "ja": "前へ", "ko": "이전"},
    "next": {"es": "Siguiente", "en": "Next", "fr": "Suivant", "de": "Weiter", "it": "Successivo", "pt": "Seguinte", "ja": "次へ", "ko": "다음"},
}


def control_text(key: str, language: str) -> str:
    return CONTROL_TEXTS.get(key, {}).get(language) or CONTROL_TEXTS.get(key, {}).get("es", key)


def language_for(value: Any) -> str:
    raw = str(value or "es").lower()
    prefix = raw.split("-", 1)[0].split("_", 1)[0]
    return LOCALE_MAP.get(prefix, "es")


def short_text(value: str, limit: int) -> str:
    value = str(value or "").strip()
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def ui_text(data: dict[str, Any], key: str, language: str, fallback: str) -> str:
    return localized(data.get("ui", {}).get(key, {}), language) or fallback


@dataclass
class NavigationSession:
    owner_id: int
    language: str = "es"
    stage: str = "root"  # root | categories | results | guide
    device_id: str | None = None
    category_id: str | None = None
    category_label: str = ""
    items: list[dict[str, Any]] = field(default_factory=list)
    page: int = 0
    selected_item: dict[str, Any] | None = None


class LaPresaBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.guild_messages = True
        # No leemos conversaciones generales: solo comprobamos la mención directa.
        intents.message_content = False
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)

        self.catalog: dict[str, Any] | None = None
        self.catalog_loaded_at: float | None = None
        self.http_session: aiohttp.ClientSession | None = None
        self.web_runner: web.AppRunner | None = None
        self.catalog_refresh_task: asyncio.Task[None] | None = None
        self.started_at = time.time()
        self.catalog_source = os.getenv("CATALOG_SOURCE_URL", DEFAULT_CATALOG_SOURCE)
        self.raw_base = os.getenv("GITHUB_RAW_BASE", DEFAULT_RAW_BASE)
        self.site_base = os.getenv("SITE_BASE_URL", DEFAULT_SITE_BASE)
        self.refresh_minutes = max(5, int(os.getenv("CATALOG_REFRESH_MINUTES", "15")))

    async def setup_hook(self) -> None:
        timeout = aiohttp.ClientTimeout(total=25)
        self.http_session = aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "LaPresaWeb/1.0"})
        await self.start_health_server()

        # La primera carga es obligatoria: no mostramos un panel sin catálogo.
        await self.refresh_catalog()
        self.catalog_refresh_task = asyncio.create_task(self.catalog_refresh_loop())

        guild_id = os.getenv("DISCORD_GUILD_ID", "").strip()
        try:
            if guild_id:
                guild = discord.Object(id=int(guild_id))
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                log.info("Comandos sincronizados en el servidor de pruebas: %s", len(synced))
            else:
                synced = await self.tree.sync()
                log.info("Comandos globales sincronizados: %s", len(synced))
        except Exception:
            log.exception("No se pudieron sincronizar los comandos; el bot continuará y se reintentará al desplegar")

    async def refresh_catalog(self) -> None:
        if self.http_session is None:
            raise RuntimeError("La sesión HTTP aún no está inicializada")
        async with self.http_session.get(self.catalog_source) as response:
            response.raise_for_status()
            source_text = await response.text()

        from catalog import extract_data_object

        new_catalog = extract_data_object(source_text)
        # Validación cruzada: todas las categorías configuradas deben existir,
        # salvo los accesos especiales de errores y catálogo completo.
        for device_id, flow in new_catalog.get("flows", {}).items():
            for option_id, _label in flow.get("options", []):
                if option_id.endswith("_errors") or option_id.endswith("_more"):
                    continue
                if option_id not in new_catalog.get("branches", {}):
                    log.warning("La categoría %s de %s no tiene una rama en branches", option_id, device_id)

        self.catalog = new_catalog
        self.catalog_loaded_at = time.time()
        log.info(
            "Catálogo actualizado desde GitHub: %s dispositivos, %s ramas y %s guías",
            len(new_catalog.get("devices", [])),
            len(new_catalog.get("branches", {})),
            len(new_catalog.get("guides", {})),
        )

    async def catalog_refresh_loop(self) -> None:
        while not self.is_closed():
            await asyncio.sleep(self.refresh_minutes * 60)
            try:
                await self.refresh_catalog()
            except asyncio.CancelledError:
                raise
            except Exception:
                # Conserva el último catálogo válido si GitHub no responde.
                log.exception("No se pudo actualizar el catálogo; se conserva la última versión cargada")

    async def start_health_server(self) -> None:
        app = web.Application()
        app.router.add_get("/", self.health_handler)
        app.router.add_get("/health", self.health_handler)
        self.web_runner = web.AppRunner(app, access_log=None)
        await self.web_runner.setup()
        port = int(os.getenv("PORT", "8080"))
        site = web.TCPSite(self.web_runner, host="0.0.0.0", port=port)
        await site.start()
        log.info("Endpoint de estado disponible en el puerto %s", port)

    async def health_handler(self, _request: web.Request) -> web.Response:
        catalog_ready = self.catalog is not None
        bot_ready = self.is_ready()
        ready = catalog_ready and bot_ready
        payload = {
            "service": "La Presa Web",
            "status": "ok" if ready else "starting",
            "bot_ready": bot_ready,
            "catalog_ready": catalog_ready,
            "guide_count": len(self.catalog.get("guides", {})) if self.catalog else 0,
            "uptime_seconds": int(time.time() - self.started_at),
        }
        return web.json_response(payload, status=200 if ready else 503)

    async def on_ready(self) -> None:
        log.info("Conectado a Discord como %s (ID %s)", self.user, self.user.id if self.user else "?")

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or self.user is None or self.catalog is None:
            return
        if self.user not in message.mentions:
            return

        session = NavigationSession(
            owner_id=message.author.id,
            language=language_for(getattr(message.author, "locale", None)),
        )
        view = NavigationView(self, session)
        try:
            sent = await message.reply(
                embed=view.make_embed(),
                view=view,
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            view.message = sent
        except discord.Forbidden:
            log.warning("No tengo permiso para responder en el canal %s", message.channel.id)
        except discord.HTTPException:
            log.exception("No se pudo publicar el panel de navegación")

    async def close(self) -> None:
        if self.catalog_refresh_task:
            self.catalog_refresh_task.cancel()
            try:
                await self.catalog_refresh_task
            except asyncio.CancelledError:
                pass
        if self.web_runner:
            await self.web_runner.cleanup()
            self.web_runner = None
        if self.http_session:
            await self.http_session.close()
            self.http_session = None
        await super().close()


class DeviceSelect(discord.ui.Select):
    def __init__(self, owner_view: "NavigationView", options: list[discord.SelectOption]) -> None:
        self.owner_view = owner_view
        super().__init__(
            placeholder=control_text("select_device", owner_view.session.language),
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.owner_view.choose_device(interaction, self.values[0])


class CategorySelect(discord.ui.Select):
    def __init__(self, owner_view: "NavigationView", options: list[discord.SelectOption]) -> None:
        self.owner_view = owner_view
        super().__init__(
            placeholder=control_text("select_category", owner_view.session.language),
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.owner_view.choose_category(interaction, self.values[0])


class GuideSelect(discord.ui.Select):
    def __init__(self, owner_view: "NavigationView", options: list[discord.SelectOption]) -> None:
        self.owner_view = owner_view
        super().__init__(
            placeholder=control_text("select_guide", owner_view.session.language),
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.owner_view.choose_guide(interaction, self.values[0])


class ActionButton(discord.ui.Button):
    def __init__(
        self,
        owner_view: "NavigationView",
        *,
        label: str,
        action: str,
        style: discord.ButtonStyle = discord.ButtonStyle.secondary,
        row: int = 1,
        disabled: bool = False,
    ) -> None:
        self.owner_view = owner_view
        self.action = action
        super().__init__(label=label, style=style, row=row, disabled=disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        actions: dict[str, Callable[[discord.Interaction], Coroutine[Any, Any, None]]] = {
            "home": self.owner_view.go_home,
            "categories": self.owner_view.go_back_to_categories,
            "results": self.owner_view.go_back_to_results,
            "previous": self.owner_view.previous_page,
            "next": self.owner_view.next_page,
        }
        handler = actions.get(self.action)
        if handler is None:
            await interaction.response.defer()
            return
        await handler(interaction)


class NavigationView(discord.ui.View):
    def __init__(self, bot: LaPresaBot, session: NavigationSession) -> None:
        super().__init__(timeout=VIEW_TIMEOUT_SECONDS)
        self.bot = bot
        self.session = session
        self.message: discord.Message | None = None
        self.build_components()

    @property
    def data(self) -> dict[str, Any]:
        return self.bot.catalog or {}

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.session.owner_id:
            await interaction.response.send_message(
                "Este panel pertenece a la persona que lo abrió. Menciona al bot o utiliza `/presa` para iniciar el tuyo.",
                ephemeral=True,
            )
            return False
        return True

    async def on_timeout(self) -> None:
        if self.message:
            try:
                await self.message.edit(view=None)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass

    def device(self) -> dict[str, Any] | None:
        return next((d for d in self.data.get("devices", []) if d.get("id") == self.session.device_id), None)

    def device_label(self) -> str:
        device = self.device()
        return localized(device.get("labels", {}), self.session.language) if device else "Dispositivo"

    def device_icon_url(self) -> str | None:
        device = self.device()
        icon = device.get("icon") if device else None
        return asset_url(icon, self.bot.raw_base) if icon else None

    def ui(self, key: str, fallback: str) -> str:
        return ui_text(self.data, key, self.session.language, fallback)

    def make_embed(self) -> discord.Embed:
        lang = self.session.language
        embed = discord.Embed(colour=PINK)
        logo_url = asset_url("img/Logo Presa.png", self.bot.raw_base)
        embed.set_author(name="La Presa Web", icon_url=logo_url)

        if self.session.stage == "root":
            embed.title = self.ui("root_question", "¿Qué consola o dispositivo tienes?")
            embed.description = self.ui(
                "root_helper",
                "Selecciona tu dispositivo para localizar la guía adecuada.",
            )
            embed.set_footer(text="· Navegación de guías · ")
            return embed

        device_name = self.device_label()
        if self.device_icon_url():
            embed.set_thumbnail(url=self.device_icon_url())

        if self.session.stage == "categories":
            embed.title = self.ui("device_question", "¿Qué quieres conseguir con {device}?").replace(
                "{device}", device_name
            )
            embed.description = self.ui(
                "device_helper",
                "Elige el objetivo más parecido a tu duda.",
            )
            embed.set_footer(text=f"{device_name} · Kelonio")
            return embed

        if self.session.stage == "results":
            embed.title = self.session.category_label or self.ui("results_title", "Guías disponibles")
            total_pages = max(1, (len(self.session.items) + PAGE_SIZE - 1) // PAGE_SIZE)
            start = self.session.page * PAGE_SIZE
            visible = self.session.items[start : start + PAGE_SIZE]
            if visible:
                lines = [f"**{start + index + 1}.** {localized(item.get('title'), lang)}" for index, item in enumerate(visible)]
                embed.description = "\n".join(lines)
            else:
                embed.description = self.ui("no_match", "No hay guías disponibles en esta categoría.")
            embed.add_field(
                name="Dispositivo",
                value=device_name,
                inline=True,
            )
            embed.add_field(name="Guías", value=str(len(self.session.items)), inline=True)
            if total_pages > 1:
                embed.set_footer(text=f"Página {self.session.page + 1}/{total_pages} · Kelonio")
            else:
                embed.set_footer(text="Selecciona una guía en el menú inferior")
            return embed

        if self.session.stage == "guide":
            item = self.session.selected_item or {}
            embed.title = short_text(localized(item.get("title"), lang) or "Guía", 256)
            desc = localized(item.get("desc"), lang) or "Abre la guía completa en el Centro de Guías."
            embed.description = short_text(desc, 3900)
            embed.add_field(name="Dispositivo", value=device_name, inline=True)
            if self.session.category_label:
                embed.add_field(name="Apartado", value=short_text(self.session.category_label, 250), inline=True)
            embed.set_footer(text="La guía se abrirá en la web")
            return embed

        embed.title = "La Presa Web"
        embed.description = "No se reconoce esta pantalla. Reinicia la navegación."
        return embed

    def build_components(self) -> None:
        self.clear_items()
        lang = self.session.language

        if self.session.stage == "root":
            devices = self.data.get("devices", [])
            by_id = {device.get("id"): device for device in devices}
            ordered = [by_id[key] for key in DEVICE_ORDER if key in by_id]
            options = [
                discord.SelectOption(
                    label=short_text(localized(device.get("labels"), lang), 100),
                    value=device["id"],
                    description=short_text(f"Abrir guías de {localized(device.get('labels'), lang)}", 100),
                    emoji=device_emoji(device["id"]),
                )
                for device in ordered[:25]
            ]
            self.add_item(DeviceSelect(self, options))
            return

        if self.session.stage == "categories":
            flow = self.data.get("flows", {}).get(self.session.device_id or {}, {})
            options = []
            for option_id, label in flow.get("options", [])[:25]:
                name = localized(label, lang)
                options.append(
                    discord.SelectOption(
                        label=short_text(name, 100),
                        value=option_id,
                        description=short_text(f"Ver guías: {name}", 100),
                    )
                )
            self.add_item(CategorySelect(self, options))
            self.add_item(ActionButton(self, label=control_text("devices", lang), action="home"))
            return

        if self.session.stage == "results":
            start = self.session.page * PAGE_SIZE
            visible = self.session.items[start : start + PAGE_SIZE]
            if visible:
                options = []
                for index, item in enumerate(visible):
                    title = localized(item.get("title"), lang) or item.get("file", "Guía")
                    desc = localized(item.get("desc"), lang)
                    options.append(
                        discord.SelectOption(
                            label=short_text(title, 100),
                            value=item.get("file", str(index)),
                            description=short_text(desc or "Abrir esta guía", 100),
                        )
                    )
                self.add_item(GuideSelect(self, options))

            total_pages = max(1, (len(self.session.items) + PAGE_SIZE - 1) // PAGE_SIZE)
            self.add_item(ActionButton(self, label=control_text("categories", lang), action="categories"))

            if total_pages > 1:
                self.add_item(ActionButton(
                    self,
                    label=control_text("previous", lang),
                    action="previous",
                    disabled=self.session.page <= 0,
                ))
                self.add_item(ActionButton(
                    self,
                    label=control_text("next", lang),
                    action="next",
                    disabled=self.session.page >= total_pages - 1,
                ))

            self.add_item(ActionButton(self, label=control_text("home", lang), action="home", style=discord.ButtonStyle.primary))
            return

        if self.session.stage == "guide":
            item = self.session.selected_item or {}
            filename = item.get("file", "")
            open_button = discord.ui.Button(
                label=self.ui("open", "Abrir guía"),
                style=discord.ButtonStyle.link,
                url=guide_url(filename, self.bot.site_base),
                row=0,
            )
            self.add_item(open_button)
            self.add_item(ActionButton(self, label="← Resultados", action="results"))
            self.add_item(ActionButton(self, label=control_text("home", lang), action="home", style=discord.ButtonStyle.primary))

    async def redraw(self, interaction: discord.Interaction) -> None:
        new_view = NavigationView(self.bot, self.session)
        await interaction.response.edit_message(embed=new_view.make_embed(), view=new_view)
        new_view.message = self.message

    async def choose_device(self, interaction: discord.Interaction, device_id: str) -> None:
        self.session.device_id = device_id
        self.session.stage = "categories"
        self.session.category_id = None
        self.session.category_label = ""
        self.session.items = []
        self.session.page = 0
        await self.redraw(interaction)

    async def choose_category(self, interaction: discord.Interaction, category_id: str) -> None:
        if not self.session.device_id:
            await interaction.response.defer()
            return
        flow = self.data.get("flows", {}).get(self.session.device_id, {})
        option = next((entry for entry in flow.get("options", []) if entry[0] == category_id), None)
        label = localized(option[1], self.session.language) if option else category_id

        if category_id.endswith("_more"):
            items = all_device_guides(self.data, self.session.device_id, self.session.language)
        elif category_id.endswith("_errors"):
            items = error_guides(self.data, self.session.device_id, self.session.language)
        else:
            items = list(self.data.get("branches", {}).get(category_id, []))

        self.session.category_id = category_id
        self.session.category_label = label
        self.session.items = items
        self.session.page = 0
        self.session.selected_item = None
        self.session.stage = "results"
        await self.redraw(interaction)

    async def choose_guide(self, interaction: discord.Interaction, filename: str) -> None:
        item = next((entry for entry in self.session.items if entry.get("file") == filename), None)
        if item is None:
            await interaction.response.send_message("No encuentro esa guía en el catálogo actual. Vuelve a abrir `/presa`.", ephemeral=True)
            return
        self.session.selected_item = item
        self.session.stage = "guide"
        await self.redraw(interaction)

    async def previous_page(self, interaction: discord.Interaction) -> None:
        self.session.page = max(0, self.session.page - 1)
        await self.redraw(interaction)

    async def next_page(self, interaction: discord.Interaction) -> None:
        total_pages = max(1, (len(self.session.items) + PAGE_SIZE - 1) // PAGE_SIZE)
        self.session.page = min(total_pages - 1, self.session.page + 1)
        await self.redraw(interaction)

    async def go_back_to_categories(self, interaction: discord.Interaction) -> None:
        self.session.stage = "categories"
        self.session.items = []
        self.session.selected_item = None
        self.session.page = 0
        await self.redraw(interaction)

    async def go_back_to_results(self, interaction: discord.Interaction) -> None:
        self.session.stage = "results"
        self.session.selected_item = None
        await self.redraw(interaction)

    async def go_home(self, interaction: discord.Interaction) -> None:
        self.session.stage = "root"
        self.session.device_id = None
        self.session.category_id = None
        self.session.category_label = ""
        self.session.items = []
        self.session.page = 0
        self.session.selected_item = None
        await self.redraw(interaction)


bot = LaPresaBot()


@bot.tree.command(name="presa", description="Abre el panel interactivo de Guías")
@app_commands.guild_only()
async def presa(interaction: discord.Interaction) -> None:
    if bot.catalog is None:
        await interaction.response.send_message(
            "El catálogo todavía se está cargando. Prueba de nuevo en unos segundos.",
            ephemeral=True,
        )
        return
    session = NavigationSession(
        owner_id=interaction.user.id,
        language=language_for(interaction.locale),
    )
    view = NavigationView(bot, session)
    await interaction.response.send_message(embed=view.make_embed(), view=view, ephemeral=True)
    try:
        view.message = await interaction.original_response()
    except discord.HTTPException:
        pass


async def main() -> None:
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "Falta DISCORD_TOKEN. Configúralo en el entorno del servidor o en el archivo .env local."
        )
    async with bot:
        await bot.start(token)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("La Presa Web se ha detenido manualmente")
