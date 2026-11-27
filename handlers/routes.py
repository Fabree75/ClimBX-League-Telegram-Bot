"""Route browsing, creation, and unified interactive route editing handlers."""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Optional

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaDocument,
    InputMediaPhoto,
    Update,
)
from telegram.ext import ContextTypes, ConversationHandler

from common import (
    ADDROUTE_CATEGORY,
    ADDROUTE_DURATION,
    ADDROUTE_NAME,
    ADDROUTE_PHOTOS,
    ADDROUTE_POINTS,
    ADDROUTE_ZONE,
    DEFAULT_ROUTE_ACTIVE_DAYS,
    EDITROUTE_CATEGORY,
    EDITROUTE_DELETE_CONFIRM,
    EDITROUTE_DURATION,
    EDITROUTE_MENU,
    EDITROUTE_NAME,
    EDITROUTE_PHOTOS,
    EDITROUTE_POINTS,
    EDITROUTE_SELECT,
    EDITROUTE_ZONE,
    MAX_MEDIA_GROUP_SIZE,
    MAX_ROUTE_ACTIVE_DAYS,
    ROUTE_CATEGORIES,
    _actor_display_name,
    _can_manage_routes,
    _clear_conversation_data,
    _extract_command_and_args,
    _extract_photo_info,
    _is_admin,
    _log_action,
    _menu_button_markup,
    _nav_markup,
    _nav_row,
    _parse_positive_int,
    _prepare_media_reply,
    _render_screen,
    _sanitize_single_line,
    _store,
    _track_ui_aux_messages,
    _with_menu_button,
    normalize_route_category,
)
from store import LeagueStore, Route

LOGGER = logging.getLogger(__name__)

_ADDROUTE_USAGE = (
    "Usage:\n"
    "• Interactive (with category & pictures): /addroute\n"
    "• Quick publish: /addroute <name> <points> [category]\n"
    "• Pipe format: /addroute <category> | <name> | <points>\n"
    f"Categories: {', '.join(ROUTE_CATEGORIES)}"
)


async def routes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """List routes with optional routesetter/admin 'all' flag and category filtering."""
    if not update.effective_message:
        return
    args = list(context.args or [])
    show_all = False
    if args and args[0].lower() == "all":
        if _can_manage_routes(update, context):
            show_all = True
        args = args[1:]
    elif args and len(args) > 1 and args[-1].lower() == "all":
        if _can_manage_routes(update, context):
            show_all = True
        args = args[:-1]

    category_filter: Optional[str] = None
    if args:
        raw_cat = " ".join(args)
        category_filter = normalize_route_category(raw_cat)
        if category_filter is None:
            await _render_screen(
                update,
                context,
                f"Unknown category '{raw_cat}'. Available categories: {', '.join(ROUTE_CATEGORIES)}.",
                reply_markup=_menu_button_markup(),
            )
            return

    store = _store(context)
    available = store.list_routes(active_only=not show_all, category=category_filter)
    if not available:
        if category_filter:
            await _render_screen(
                update,
                context,
                f"No routes found in category '{category_filter}'.",
                reply_markup=_menu_button_markup(),
            )
        else:
            await _render_screen(
                update,
                context,
                "No routes have been published yet.",
                reply_markup=_menu_button_markup(),
            )
        return

    user_id = update.effective_user.id if update.effective_user else None
    statuses = store.get_student_route_statuses(user_id) if user_id else {}

    grouped: dict[Optional[str], list[Route]] = {}
    for route in available:
        grouped.setdefault(route.category, []).append(route)

    ordered_keys: list[Optional[str]] = [cat for cat in ROUTE_CATEGORIES if cat in grouped]
    if None in grouped:
        ordered_keys.append(None)

    lines: list[str] = []
    completed_count = 0
    active_count = 0
    earned_active_points = 0
    show_headers = category_filter is not None or any(r.category is not None for r in available)

    for key in ordered_keys:
        if show_headers:
            header = f"📍 {key}" if key is not None else "📍 Other"
            if lines:
                lines.append("")
            lines.append(header)

        for route in grouped[key]:
            if route.active:
                active_count += 1
            status = statuses.get(route.id)
            if status == "approved":
                badge = "✅ "
                status_suffix = " (Completed)"
                if route.active:
                    completed_count += 1
                    earned_active_points += route.points
            elif status == "zone":
                badge = "🔶 "
                z_pts = (
                    store.get_student_route_zone_points(user_id, route.id)
                    if user_id
                    else (route.zone_points or 0)
                )
                status_suffix = f" (Zone: {z_pts} pts)"
                if route.active:
                    earned_active_points += z_pts
            elif status == "pending":
                badge = "⏳ "
                z_pts = store.get_student_route_zone_points(user_id, route.id) if user_id else 0
                if z_pts > 0:
                    status_suffix = f" (Pending review; Zone: {z_pts} pts)"
                    if route.active:
                        earned_active_points += z_pts
                else:
                    status_suffix = " (Pending review)"
            else:
                badge = ""
                status_suffix = ""

            zone_info = f" (zone: {route.zone_points} pts)" if route.zone_points is not None else ""
            pic_suffix = f" [📸 {route.photo_count}]" if route.photo_count > 0 else ""
            inactive_suffix = "" if route.active else " [Inactive]"
            lines.append(
                f"{badge}#{route.id}: {route.name} - {route.points} points{zone_info}"
                f"{pic_suffix}{status_suffix}{inactive_suffix}"
            )

    if user_id and store.is_registered(user_id):
        profile_info = store.get_student_profile(user_id)
        total_points = int(profile_info["points"]) if profile_info else earned_active_points
        if category_filter is not None:
            lines.append(
                f"\n{category_filter} progress: {completed_count}/{active_count} "
                f"active routes completed ({earned_active_points} pts)"
            )
        elif total_points != earned_active_points:
            lines.append(
                f"\nProgress: {completed_count}/{active_count} active routes completed "
                f"({earned_active_points} pts active, {total_points} pts total)"
            )
        else:
            lines.append(
                f"\nProgress: {completed_count}/{active_count} active routes completed ({total_points} pts)"
            )

    lines.append("Tip: Use /route <id> for full details & pictures, or /routes <category> to filter.")
    info_cb = "gui:cmd:route_all" if show_all else "gui:cmd:route"
    reply_markup = _with_menu_button(
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔍 Route Info", callback_data=info_cb)]]
        )
    )
    await _render_screen(
        update,
        context,
        "\n".join(lines),
        reply_markup=reply_markup,
    )


def _format_route_duration(route: Route) -> str:
    """Format a route's active duration / expiration timestamp for display."""
    if route.expires_at is None:
        return "Permanent"
    try:
        exp_dt = dt.datetime.strptime(route.expires_at, "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=dt.timezone.utc
        )
    except ValueError:
        return route.expires_at
    now = dt.datetime.now(dt.timezone.utc)
    remaining = exp_dt - now
    date_label = exp_dt.strftime("%Y-%m-%d %H:%M UTC")
    if remaining <= dt.timedelta(0):
        return f"Expired ({date_label})"
    days = remaining.days
    hours = remaining.seconds // 3600
    if days >= 1:
        day_word = "day" if days == 1 else "days"
        rem_str = f"{days} {day_word} left"
    elif hours >= 1:
        rem_str = f"{hours}h left"
    else:
        rem_str = "< 1h left"
    return f"Until {date_label} ({rem_str})"


def _format_route_creator(
    route: Route, store: Optional[LeagueStore] = None
) -> Optional[str]:
    """Return a display label for who added the route, or None for legacy routes."""
    if route.created_by_name:
        return route.created_by_name
    if route.created_by_id is not None:
        if store is not None:
            st = store.get_student(route.created_by_id)
            if st is not None:
                name = str(st["full_name"])
                if st["username"]:
                    return f"{name} (@{st['username']})"
                return name
        return f"ID {route.created_by_id}"
    return None


def _post_addroute_markup() -> InlineKeyboardMarkup:
    """Buttons shown after publishing a route: All Routes list + Open Menu."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🧗 All Routes", callback_data="gui:cmd:routes_all")],
            [InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")],
        ]
    )


def _format_route_details_text(
    details: dict[str, Any], store: Optional[LeagueStore] = None, user_id: Optional[int] = None
) -> str:
    route: Route = details["route"]
    photos: list[dict[str, Any]] = details["photos"]
    completions_count: int = details["completions_count"]
    zones_count: int = details.get("zones_count", 0)
    pending_count: int = details["pending_count"]
    user_status: Optional[str] = details["user_status"]

    climber_word = "climber" if completions_count == 1 else "climbers"
    lines = [
        f"🧗 Route #{route.id}: {route.name}",
        f"📍 Location: {route.category or 'Uncategorized'}",
        f"🏆 Points: {route.points} pts",
    ]
    if route.zone_points is not None:
        lines.append(f"🔶 Zone Points: {route.zone_points} pts")
    creator = _format_route_creator(route, store=store)
    if creator:
        lines.append(f"👤 Added by: {creator}")
    lines.extend(
        [
            f"⏱️ Active Time: {_format_route_duration(route)}",
            f"📌 Status: {'Active' if route.active else 'Inactive (archived)'}",
            f"🏅 Completions: {completions_count} {climber_word}"
            + (f" ({zones_count} zone)" if zones_count > 0 else ""),
            f"📸 Pictures: {len(photos)}",
        ]
    )
    if pending_count > 0:
        lines.append(f"⏳ Pending submissions: {pending_count}")
    if user_status == "approved":
        lines.append("✅ Your status: Completed (Top)")
    elif user_status == "zone":
        z_pts = (
            store.get_student_route_zone_points(user_id, route.id)
            if (store and user_id)
            else (route.zone_points or 0)
        )
        lines.append(
            f"🔶 Your status: Zone reached ({z_pts} pts) — use /submit {route.id} if you top it!"
        )
    elif user_status == "pending":
        lines.append("⏳ Your status: Pending review")
    elif route.active:
        is_reg = bool(store and user_id is not None and store.is_registered(user_id))
        if is_reg:
            lines.append(f"📝 Your status: Not submitted yet (use /submit {route.id})")
        else:
            lines.append("📝 Register with /register to submit climbs for this route.")
    return "\n".join(lines)


async def _send_route_details(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    message: Any,
    store: LeagueStore,
    route_id: int,
    user_id: Optional[int],
) -> None:
    details = store.get_route_details(route_id, telegram_id=user_id)
    if details is None:
        await _render_screen(
            update,
            context,
            f"Route #{route_id} not found.",
            reply_markup=_menu_button_markup(),
        )
        return

    route: Route = details["route"]
    list_cb = (
        "gui:cmd:routes_all"
        if (not route.active and _can_manage_routes(update, context))
        else "gui:cmd:routes"
    )
    markup = _with_menu_button(
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("🧗 All Routes", callback_data=list_cb)]]
        )
    )
    info_text = _format_route_details_text(details, store=store, user_id=user_id)
    photos = details["photos"]
    if not photos:
        await _render_screen(update, context, info_text, reply_markup=markup)
        return

    await _prepare_media_reply(update, context)
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    chat_id_int = chat_id if isinstance(chat_id, int) else None
    try:
        if len(photos) == 1:
            photo = photos[0]
            if photo["media_type"] == "document":
                sent = await message.reply_document(document=photo["file_id"])
            else:
                sent = await message.reply_photo(photo=photo["file_id"])
            _track_ui_aux_messages(context, sent, fallback_chat_id=chat_id_int)
        else:
            media_types = {p["media_type"] for p in photos}
            if len(media_types) == 1:
                only_type = next(iter(media_types))
                for idx in range(0, len(photos), MAX_MEDIA_GROUP_SIZE):
                    batch = photos[idx : idx + MAX_MEDIA_GROUP_SIZE]
                    media_items = [
                        InputMediaDocument(media=item["file_id"])
                        if only_type == "document"
                        else InputMediaPhoto(media=item["file_id"])
                        for item in batch
                    ]
                    sent = await message.reply_media_group(media=media_items)
                    _track_ui_aux_messages(context, sent, fallback_chat_id=chat_id_int)
            else:
                for item in photos:
                    if item["media_type"] == "document":
                        sent = await message.reply_document(document=item["file_id"])
                    else:
                        sent = await message.reply_photo(photo=item["file_id"])
                    _track_ui_aux_messages(context, sent, fallback_chat_id=chat_id_int)
        await _render_screen(
            update,
            context,
            info_text,
            reply_markup=markup,
            track=True,
            delete_previous=False,
            force_new=True,
        )
    except Exception:
        LOGGER.warning("Failed to send pictures for route %s", route_id)
        await _render_screen(
            update,
            context,
            f"{info_text}\n\n⚠️ Could not load route picture(s).",
            reply_markup=markup,
            track=True,
            delete_previous=False,
            force_new=True,
        )


async def route_info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display an inline route picker or full route details + pictures for /route <id>."""
    if not update.effective_message:
        return
    store = _store(context)
    args = list(context.args or [])
    show_all = False
    if len(args) == 1 and args[0].lower() == "all":
        show_all = _can_manage_routes(update, context)
        args = []

    if not args:
        picker_routes = store.list_routes(active_only=not show_all)
        if not picker_routes:
            await _render_screen(
                update,
                context,
                "No routes have been published yet."
                if show_all
                else "No active routes have been published yet.",
                reply_markup=_menu_button_markup(),
            )
            return
        keyboard = [
            [
                InlineKeyboardButton(
                    f"#{r.id} {r.name} ({r.points} pts"
                    + (f" · {r.category}" if r.category else "")
                    + ("" if r.active else " · Inactive")
                    + ")",
                    callback_data=f"route:view:{r.id}",
                )
            ]
            for r in picker_routes[:25]
        ]
        list_cb = "gui:cmd:routes_all" if show_all else "gui:cmd:routes"
        keyboard.append(
            [InlineKeyboardButton("🧗 All Routes", callback_data=list_cb)]
        )
        keyboard.append([InlineKeyboardButton("📋 Open Menu", callback_data="gui:menu")])
        await _render_screen(
            update,
            context,
            "Select a route to view its full info & pictures (or use /route <route_id>):",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return

    route_id = _parse_positive_int(args[0], strip_hash=True)
    if route_id is None or len(args) > 1:
        await _render_screen(
            update,
            context,
            "Usage: /route <route_id>",
            reply_markup=_menu_button_markup(),
        )
        return

    user_id = update.effective_user.id if update.effective_user else None
    await _send_route_details(
        update, context, update.effective_message, store, route_id, user_id
    )


async def route_view_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline route:view:<route_id> button clicks."""
    query = update.callback_query
    if not query:
        return
    data = query.data or ""
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "route" or parts[1] != "view":
        await query.answer("Invalid route selection.", show_alert=True)
        return
    route_id = _parse_positive_int(parts[2])
    if route_id is None:
        await query.answer("Invalid route ID.", show_alert=True)
        return
    await query.answer()
    if query.message:
        user_id = update.effective_user.id if update.effective_user else None
        await _send_route_details(
            update, context, query.message, _store(context), route_id, user_id
        )


def _parse_addroute_args(raw_args: str) -> Optional[tuple[str, int, Optional[str]]]:
    """Parses direct /addroute arguments into (name, points, category) or None if invalid."""
    cleaned = raw_args.strip()
    if not cleaned:
        return None

    if "|" in cleaned:
        parts = [_sanitize_single_line(part) for part in cleaned.split("|")]
        if len(parts) == 2:
            name, points_str = parts
            points = _parse_positive_int(points_str)
            if name and points is not None:
                return name, points, None
            return None
        if len(parts) == 3:
            first, middle, last = parts
            cat_first = normalize_route_category(first)
            pts_last = _parse_positive_int(last)
            if cat_first is not None and middle and pts_last is not None:
                return middle, pts_last, cat_first
            cat_last = normalize_route_category(last)
            pts_mid = _parse_positive_int(middle)
            if first and pts_mid is not None and cat_last is not None:
                return first, pts_mid, cat_last
            return None
        return None

    tokens = cleaned.split()
    if len(tokens) < 2:
        return None

    points = _parse_positive_int(tokens[-1])
    if points is not None:
        name = _sanitize_single_line(" ".join(tokens[:-1]))
        if name:
            return name, points, None

    for cat_len in (2, 1):
        if len(tokens) >= cat_len + 2:
            cat = normalize_route_category(" ".join(tokens[-cat_len:]))
            pts = _parse_positive_int(tokens[-cat_len - 1])
            name = _sanitize_single_line(" ".join(tokens[: -cat_len - 1]))
            if cat is not None and pts is not None and name:
                return name, pts, cat

    return None


def _addroute_category_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(ROUTE_CATEGORIES[0], callback_data="addroute:cat:0"),
                InlineKeyboardButton(ROUTE_CATEGORIES[1], callback_data="addroute:cat:1"),
            ],
            [
                InlineKeyboardButton(ROUTE_CATEGORIES[2], callback_data="addroute:cat:2"),
                InlineKeyboardButton(ROUTE_CATEGORIES[3], callback_data="addroute:cat:3"),
            ],
            [InlineKeyboardButton("Cancel ❌", callback_data="addroute:cancel")],
        ]
    )


def _addroute_photos_keyboard(
    photo_count: int, zone_points: Optional[int] = None, points: int = 0
) -> InlineKeyboardMarkup:
    done_label = "Publish Route ✅" if photo_count > 0 else "Skip Pictures & Publish ✅"
    rows: list[list[InlineKeyboardButton]] = []
    if points > 1:
        zone_label = (
            f"🔶 Zone: {zone_points} pts (Change)"
            if zone_points is not None
            else "🔶 Set Zone Points"
        )
        rows.append([InlineKeyboardButton(zone_label, callback_data="addroute:setzone")])
    rows.append([InlineKeyboardButton(done_label, callback_data="addroute:done")])
    rows.append(_nav_row(back_cb="addroute:back", cancel_cb="addroute:cancel"))
    return InlineKeyboardMarkup(rows)


def _addroute_duration_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"⏱️ Default ({DEFAULT_ROUTE_ACTIVE_DAYS} days)",
                    callback_data="addroute:dur:default",
                ),
                InlineKeyboardButton("♾️ Permanent", callback_data="addroute:dur:permanent"),
            ],
            _nav_row(back_cb="addroute:back", cancel_cb="addroute:cancel"),
        ]
    )


def _addroute_zone_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Skip Zone ➡️", callback_data="addroute:skipzone")],
            _nav_row(back_cb="addroute:back", cancel_cb="addroute:cancel"),
        ]
    )


def _format_published_message(
    route_id: int,
    category: Optional[str],
    points: int,
    photo_count: int,
    zone_points: Optional[int] = None,
    active_days: Optional[int] = DEFAULT_ROUTE_ACTIVE_DAYS,
) -> str:
    details: list[str] = []
    if category is not None:
        details.append(category)
    details.append(f"{points} pts")
    if zone_points is not None:
        details.append(f"zone {zone_points} pts")
    if active_days is None:
        details.append("Permanent")
    else:
        day_word = "day" if active_days == 1 else "days"
        details.append(f"{active_days} {day_word}")
    if photo_count > 0:
        pic_word = "picture" if photo_count == 1 else "pictures"
        details.append(f"{photo_count} {pic_word}")
    return f"Route #{route_id} published ({', '.join(details)})."


async def _prompt_addroute_category(
    update: Update, context: ContextTypes.DEFAULT_TYPE, *, prefix: str = ""
) -> int:
    current = context.user_data.get("addroute_category")
    cur_note = f"\nCurrent category: {current}" if current else ""
    await _render_screen(
        update,
        context,
        f"{prefix}📍 Where is this route located?{cur_note}\n"
        "Choose a category below (or type one: Arkose, ENSTA gym, Pan, Outdoors), or /cancel:",
        reply_markup=_addroute_category_keyboard(),
    )
    return ADDROUTE_CATEGORY


async def _prompt_addroute_name(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    category = context.user_data.get("addroute_category") or "Uncategorized"
    current = context.user_data.get("addroute_name")
    cur_note = f" (current: '{current}')" if current else ""
    await _render_screen(
        update,
        context,
        f"📍 Category: {category}\nWhat is the route name?{cur_note} (or /cancel)",
        reply_markup=_nav_markup(back_cb="addroute:back", cancel_cb="addroute:cancel"),
    )
    return ADDROUTE_NAME


async def _prompt_addroute_points(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    name = context.user_data.get("addroute_name") or "this route"
    current = context.user_data.get("addroute_points")
    cur_note = f" (current: {current})" if current is not None else ""
    await _render_screen(
        update,
        context,
        f"How many points is '{name}' worth?{cur_note} (positive integer, or /cancel)",
        reply_markup=_nav_markup(back_cb="addroute:back", cancel_cb="addroute:cancel"),
    )
    return ADDROUTE_POINTS


async def _prompt_addroute_duration(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    name = context.user_data.get("addroute_name") or "this route"
    cur_note = ""
    if "addroute_active_days" in context.user_data:
        cur_days = context.user_data["addroute_active_days"]
        cur_note = (
            "\nCurrent: Permanent"
            if cur_days is None
            else f"\nCurrent: {cur_days} {'day' if cur_days == 1 else 'days'}"
        )
    await _render_screen(
        update,
        context,
        f"⏱️ How long should '{name}' stay active before automatically deactivating?{cur_note}\n"
        f"Enter a number of days (e.g. 14), tap Default ({DEFAULT_ROUTE_ACTIVE_DAYS} days) or Permanent below, or /cancel:",
        reply_markup=_addroute_duration_keyboard(),
    )
    return ADDROUTE_DURATION


async def _start_interactive_addroute(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    initial_photo: Optional[tuple[str, str]],
) -> int:
    _clear_conversation_data(context)
    photos = [initial_photo] if initial_photo is not None else []
    context.user_data["addroute_photos"] = photos
    prefix = "📸 Initial picture saved.\n\n" if photos else ""
    return await _prompt_addroute_category(update, context, prefix=prefix)


async def add_route_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Start /addroute interactively or publish immediately when arguments are provided."""
    if not update.effective_message:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await _render_screen(
            update,
            context,
            "Routesetter or admin access required.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    raw_args = " ".join(context.args) if context.args else ""
    if not raw_args:
        return await _start_interactive_addroute(update, context, None)

    parsed = _parse_addroute_args(raw_args)
    if parsed is None:
        await _render_screen(
            update, context, _ADDROUTE_USAGE, reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END

    _clear_conversation_data(context)
    name, points, category = parsed
    creator_id = update.effective_user.id if update.effective_user else None
    creator_name = _actor_display_name(update, context)
    route_id = _store(context).add_route(
        name,
        points,
        category=category,
        created_by_id=creator_id,
        created_by_name=creator_name,
        active_days=DEFAULT_ROUTE_ACTIVE_DAYS,
    )
    _log_action(
        update,
        context,
        "add_route",
        target_type="route",
        target_id=route_id,
        details=f"Route #{route_id} '{name}' ({points} pts"
        + (f", {category}" if category else "")
        + f", {DEFAULT_ROUTE_ACTIVE_DAYS} days)",
    )
    await _render_screen(
        update,
        context,
        _format_published_message(
            route_id, category, points, 0, active_days=DEFAULT_ROUTE_ACTIVE_DAYS
        ),
        reply_markup=_post_addroute_markup(),
        track=False,
    )
    return ConversationHandler.END


async def add_route_caption_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle /addroute sent directly as a photo or image document caption."""
    if not update.effective_message:
        return ConversationHandler.END
    message = update.effective_message
    bot_username = getattr(context.bot, "username", None)
    parsed_cmd = _extract_command_and_args(message.caption or "", bot_username)
    if parsed_cmd is None or parsed_cmd[0] != "addroute":
        return ConversationHandler.END

    if not _can_manage_routes(update, context):
        await _render_screen(
            update,
            context,
            "Routesetter or admin access required.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    photo_info = _extract_photo_info(message)
    if photo_info is None:
        await _render_screen(
            update,
            context,
            "Please attach a valid image/photo.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END
    file_id, media_type = photo_info

    raw_args = parsed_cmd[1].strip()
    if not raw_args:
        return await _start_interactive_addroute(update, context, (media_type, file_id))

    parsed = _parse_addroute_args(raw_args)
    if parsed is None:
        await _render_screen(
            update, context, _ADDROUTE_USAGE, reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END

    _clear_conversation_data(context)
    name, points, category = parsed
    creator_id = update.effective_user.id if update.effective_user else None
    creator_name = _actor_display_name(update, context)
    route_id = _store(context).add_route(
        name,
        points,
        category=category,
        photos=[(media_type, file_id)],
        created_by_id=creator_id,
        created_by_name=creator_name,
        active_days=DEFAULT_ROUTE_ACTIVE_DAYS,
    )
    _log_action(
        update,
        context,
        "add_route",
        target_type="route",
        target_id=route_id,
        details=f"Route #{route_id} '{name}' ({points} pts"
        + (f", {category}" if category else "")
        + f", {DEFAULT_ROUTE_ACTIVE_DAYS} days, 1 photo)",
    )
    await _render_screen(
        update,
        context,
        _format_published_message(
            route_id, category, points, 1, active_days=DEFAULT_ROUTE_ACTIVE_DAYS
        ),
        reply_markup=_post_addroute_markup(),
        track=False,
    )
    return ConversationHandler.END


async def _cancel_addroute_callback(
    query: Any, update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    _clear_conversation_data(context)
    await query.answer("Cancelled.")
    await _render_screen(
        update, context, "Cancelled.", reply_markup=_menu_button_markup()
    )
    return ConversationHandler.END


async def _select_addroute_category(
    update: Update, context: ContextTypes.DEFAULT_TYPE, category: str
) -> int:
    context.user_data["addroute_category"] = category
    return await _prompt_addroute_name(update, context)


async def _enter_addroute_photos_step(
    update: Update, context: ContextTypes.DEFAULT_TYPE, prompt: str
) -> int:
    photos = context.user_data.get("addroute_photos") or []
    z_val = context.user_data.get("addroute_zone_points")
    points = int(context.user_data.get("addroute_points") or 0)
    await _render_screen(
        update,
        context,
        prompt,
        reply_markup=_addroute_photos_keyboard(len(photos), z_val, points),
    )
    return ADDROUTE_PHOTOS


async def addroute_category_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle category selection or cancel buttons in /addroute."""
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END

    data = query.data or ""
    if data == "addroute:cancel":
        return await _cancel_addroute_callback(query, update, context)

    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "addroute" or parts[1] != "cat":
        await query.answer("Invalid category selection.", show_alert=True)
        return ADDROUTE_CATEGORY

    try:
        category = ROUTE_CATEGORIES[int(parts[2])]
    except (ValueError, IndexError):
        await query.answer("Invalid category selection.", show_alert=True)
        return ADDROUTE_CATEGORY

    await query.answer(f"Selected {category}")
    return await _select_addroute_category(update, context, category)


async def addroute_category_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle typed category name or index during /addroute."""
    if not update.effective_message:
        return ConversationHandler.END
    raw = (update.effective_message.text or "").strip()
    category: Optional[str] = None
    if raw.isascii() and raw.isdigit():
        idx = int(raw) - 1
        if 0 <= idx < len(ROUTE_CATEGORIES):
            category = ROUTE_CATEGORIES[idx]
    else:
        category = normalize_route_category(raw)

    if category is None:
        await _render_screen(
            update,
            context,
            f"Please choose one of: {', '.join(ROUTE_CATEGORIES)} (or tap a button below), or /cancel.",
            reply_markup=_addroute_category_keyboard(),
        )
        return ADDROUTE_CATEGORY

    return await _select_addroute_category(update, context, category)


async def addroute_name_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle Back or Cancel buttons during ADDROUTE_NAME."""
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END
    data = query.data or ""
    if data == "addroute:cancel":
        return await _cancel_addroute_callback(query, update, context)
    if data == "addroute:back":
        await query.answer()
        return await _prompt_addroute_category(update, context)
    await query.answer("Invalid action.", show_alert=True)
    return ADDROUTE_NAME


async def addroute_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Store route name and ask for top points."""
    if not update.effective_message:
        return ConversationHandler.END
    name = _sanitize_single_line(update.effective_message.text or "")
    if not name:
        await _render_screen(
            update,
            context,
            "Please enter a valid route name, or /cancel.",
            reply_markup=_nav_markup(back_cb="addroute:back", cancel_cb="addroute:cancel"),
        )
        return ADDROUTE_NAME
    context.user_data["addroute_name"] = name
    return await _prompt_addroute_points(update, context)


async def addroute_points_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle Back or Cancel buttons during ADDROUTE_POINTS."""
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END
    data = query.data or ""
    if data == "addroute:cancel":
        return await _cancel_addroute_callback(query, update, context)
    if data == "addroute:back":
        await query.answer()
        return await _prompt_addroute_name(update, context)
    await query.answer("Invalid action.", show_alert=True)
    return ADDROUTE_POINTS


async def _enter_addroute_photos_from_duration(
    update: Update, context: ContextTypes.DEFAULT_TYPE, duration_note: str
) -> int:
    points = int(context.user_data.get("addroute_points") or 0)
    existing_photos = context.user_data.setdefault("addroute_photos", [])
    photo_count = len(existing_photos)
    if points <= 1:
        if photo_count > 0:
            body = (
                f"📸 {photo_count} picture(s) already attached (1-point routes cannot have partial zone points).\n"
                "Send more pictures if you'd like, or tap Publish Route ✅ (or send /done) to publish."
            )
        else:
            body = (
                "📸 Send one or more pictures of the route (1-point routes cannot have partial zone points).\n"
                "When finished, tap Publish Route ✅ (or send /done, or /skip for no pictures)."
            )
    elif photo_count > 0:
        body = (
            f"📸 {photo_count} picture(s) already attached.\n"
            "Send more pictures if you'd like, tap 🔶 Set Zone Points for partial points, "
            "or tap Publish Route ✅ (or send /done) to publish."
        )
    else:
        body = (
            "📸 Send one or more pictures of the route (or tap 🔶 Set Zone Points to configure partial points).\n"
            "When finished, tap Publish Route ✅ (or send /done, or /skip for no pictures)."
        )
    prompt = f"{duration_note}\n\n{body}" if duration_note else body
    return await _enter_addroute_photos_step(update, context, prompt)


async def addroute_points(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Store top points and ask how long the route should remain active."""
    if not update.effective_message:
        return ConversationHandler.END
    points = _parse_positive_int(update.effective_message.text or "")
    if points is None:
        await _render_screen(
            update,
            context,
            "Please enter a valid positive whole number for points (e.g. 20), or /cancel.",
            reply_markup=_nav_markup(back_cb="addroute:back", cancel_cb="addroute:cancel"),
        )
        return ADDROUTE_POINTS

    context.user_data["addroute_points"] = points
    if points <= 1:
        context.user_data["addroute_zone_points"] = None
    elif (
        context.user_data.get("addroute_zone_points") is not None
        and int(context.user_data["addroute_zone_points"]) >= points
    ):
        context.user_data["addroute_zone_points"] = None
    return await _prompt_addroute_duration(update, context)


async def addroute_duration_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle Default / Permanent / Back / Cancel buttons in ADDROUTE_DURATION."""
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END

    data = query.data or ""
    if data == "addroute:cancel":
        return await _cancel_addroute_callback(query, update, context)
    if data == "addroute:back":
        await query.answer()
        return await _prompt_addroute_points(update, context)

    if data == "addroute:dur:default":
        context.user_data["addroute_active_days"] = DEFAULT_ROUTE_ACTIVE_DAYS
        await query.answer(f"Active for {DEFAULT_ROUTE_ACTIVE_DAYS} days")
        return await _enter_addroute_photos_from_duration(
            update,
            context,
            f"⏱️ Active time set to {DEFAULT_ROUTE_ACTIVE_DAYS} days (default).",
        )

    if data == "addroute:dur:permanent":
        context.user_data["addroute_active_days"] = None
        await query.answer("Set to Permanent")
        return await _enter_addroute_photos_from_duration(
            update,
            context,
            "♾️ Active time set to Permanent (never auto-deactivates).",
        )

    await query.answer("Invalid option.", show_alert=True)
    return ADDROUTE_DURATION


async def addroute_duration_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle typed number of days, 'default', or 'permanent' in ADDROUTE_DURATION."""
    if not update.effective_message:
        return ConversationHandler.END
    raw = (update.effective_message.text or "").strip().lower()
    if raw in {"default", "skip"}:
        context.user_data["addroute_active_days"] = DEFAULT_ROUTE_ACTIVE_DAYS
        return await _enter_addroute_photos_from_duration(
            update,
            context,
            f"⏱️ Active time set to {DEFAULT_ROUTE_ACTIVE_DAYS} days (default).",
        )
    if raw in {"permanent", "perm", "forever", "none", "infinite", "inf"}:
        context.user_data["addroute_active_days"] = None
        return await _enter_addroute_photos_from_duration(
            update,
            context,
            "♾️ Active time set to Permanent (never auto-deactivates).",
        )

    days = _parse_positive_int(raw)
    if days is None or days > MAX_ROUTE_ACTIVE_DAYS:
        await _render_screen(
            update,
            context,
            f"Please enter a valid number of days (1 to {MAX_ROUTE_ACTIVE_DAYS}), "
            f"'default' ({DEFAULT_ROUTE_ACTIVE_DAYS} days), 'permanent', or tap a button below (or /cancel).",
            reply_markup=_addroute_duration_keyboard(),
        )
        return ADDROUTE_DURATION

    context.user_data["addroute_active_days"] = days
    day_word = "day" if days == 1 else "days"
    return await _enter_addroute_photos_from_duration(
        update,
        context,
        f"⏱️ Active time set to {days} {day_word}.",
    )


async def addroute_duration_skip(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Use default active duration (20 days) when /skip is sent in ADDROUTE_DURATION."""
    if not update.effective_message:
        return ConversationHandler.END
    context.user_data["addroute_active_days"] = DEFAULT_ROUTE_ACTIVE_DAYS
    return await _enter_addroute_photos_from_duration(
        update,
        context,
        f"⏱️ Active time set to {DEFAULT_ROUTE_ACTIVE_DAYS} days (default).",
    )


async def addroute_zone_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Validate and save optional partial zone points during /addroute."""
    if not update.effective_message:
        return ConversationHandler.END
    points = int(context.user_data.get("addroute_points") or 0)
    if points <= 1:
        context.user_data["addroute_zone_points"] = None
        return await _enter_addroute_photos_step(
            update,
            context,
            "Routes worth 1 point cannot have partial zone points.\n"
            "Send route picture(s), or tap Publish Route ✅ (or send /done):",
        )

    raw = (update.effective_message.text or "").strip().lower()
    if raw in {"none", "skip", "0", "off"}:
        context.user_data["addroute_zone_points"] = None
        zone_msg = "Zone points cleared."
    else:
        zone_pts = _parse_positive_int(raw)
        if zone_pts is None or zone_pts >= points:
            await _render_screen(
                update,
                context,
                f"Please enter a positive integer strictly less than {points} (1 to {points - 1}, or 'none' to skip), or /cancel.",
                reply_markup=_addroute_zone_keyboard(),
            )
            return ADDROUTE_ZONE
        context.user_data["addroute_zone_points"] = zone_pts
        zone_msg = f"🔶 Zone points set to {zone_pts} pts."

    return await _enter_addroute_photos_step(
        update,
        context,
        f"{zone_msg}\nSend route picture(s), or tap Publish Route ✅ (or send /done):",
    )


async def addroute_zone_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle Skip Zone, Back, or Cancel inline buttons during ADDROUTE_ZONE."""
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END
    data = query.data or ""
    if data == "addroute:cancel":
        return await _cancel_addroute_callback(query, update, context)
    await query.answer()
    return await _enter_addroute_photos_step(
        update,
        context,
        "📸 Send route picture(s), or tap Publish Route ✅ (or send /done):",
    )


async def addroute_zone_skip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Skip zone configuration via /skip during /addroute."""
    if not update.effective_message:
        return ConversationHandler.END
    return await _enter_addroute_photos_step(
        update,
        context,
        "Skipped zone points.\n📸 Send route picture(s), or tap Publish Route ✅ (or send /done):",
    )


async def addroute_zone_non_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Prompt again for numeric zone points with dynamic upper bound."""
    if update.effective_message:
        points = int(context.user_data.get("addroute_points") or 0)
        if points <= 1:
            return await _enter_addroute_photos_step(
                update,
                context,
                "Routes worth 1 point cannot have partial zone points.\n"
                "Send route picture(s), or tap Publish Route ✅ (or send /done):",
            )
        await _render_screen(
            update,
            context,
            f"Please enter a whole number between 1 and {points - 1} (or 'none' / /skip), or /cancel.",
            reply_markup=_addroute_zone_keyboard(),
        )
    return ADDROUTE_ZONE


async def addroute_receive_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Append an uploaded route picture during /addroute."""
    if not update.effective_message:
        return ConversationHandler.END
    photo_info = _extract_photo_info(update.effective_message)
    if photo_info is None:
        return await _enter_addroute_photos_step(
            update,
            context,
            "Please send a picture (photo), or send /done (or /skip) to publish, or /cancel.",
        )
    file_id, media_type = photo_info
    photos: list[tuple[str, str]] = context.user_data.setdefault("addroute_photos", [])
    photos.append((media_type, file_id))
    return await _enter_addroute_photos_step(
        update,
        context,
        f"📸 Picture #{len(photos)} added. Send another picture, or send /done (or tap Publish Route ✅) to publish.",
    )


async def addroute_photos_non_image(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Prompt for valid route picture while preserving Publish/Back/Cancel buttons."""
    return await _enter_addroute_photos_step(
        update,
        context,
        "Please send a picture (photo), or send /done (or /skip) to publish, or /cancel.",
    )


async def _finalize_addroute(
    message: Any, update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    category = context.user_data.get("addroute_category")
    name = context.user_data.get("addroute_name")
    points = context.user_data.get("addroute_points")
    has_duration = "addroute_active_days" in context.user_data
    active_days: Optional[int] = (
        context.user_data.get("addroute_active_days")
        if has_duration
        else DEFAULT_ROUTE_ACTIVE_DAYS
    )
    zone_points = context.user_data.get("addroute_zone_points")
    photos: list[tuple[str, str]] = list(context.user_data.get("addroute_photos") or [])
    _clear_conversation_data(context)

    if not name or points is None:
        await _render_screen(
            update,
            context,
            "Route creation session expired. Please run /addroute again.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    pts_int = int(points)
    z_int = int(zone_points) if (zone_points is not None and pts_int > 1) else None
    creator_id = update.effective_user.id if update.effective_user else None
    creator_name = _actor_display_name(update, context)
    route_id = _store(context).add_route(
        name,
        pts_int,
        category=category,
        photos=photos,
        zone_points=z_int,
        created_by_id=creator_id,
        created_by_name=creator_name,
        active_days=active_days,
    )
    dur_label = "Permanent" if active_days is None else f"{active_days} days"
    _log_action(
        update,
        context,
        "add_route",
        target_type="route",
        target_id=route_id,
        details=f"Route #{route_id} '{name}' ({pts_int} pts"
        + (f", {category}" if category else "")
        + (f", zone {z_int}" if z_int else "")
        + f", {dur_label}, {len(photos)} photos)",
    )
    await _render_screen(
        update,
        context,
        _format_published_message(
            route_id,
            category,
            pts_int,
            len(photos),
            z_int,
            active_days=active_days,
        ),
        reply_markup=_post_addroute_markup(),
        track=False,
    )
    return ConversationHandler.END


async def addroute_photos_done(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Publish route when /done or /skip is sent."""
    if not update.effective_message:
        return ConversationHandler.END
    return await _finalize_addroute(update.effective_message, update, context)


async def addroute_photos_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle Set Zone Points, Back, Publish Route, or Cancel buttons in /addroute."""
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END

    data = query.data or ""
    if data == "addroute:cancel":
        return await _cancel_addroute_callback(query, update, context)

    if data == "addroute:back":
        await query.answer()
        return await _prompt_addroute_duration(update, context)

    if data == "addroute:setzone":
        points = int(context.user_data.get("addroute_points") or 0)
        if points <= 1:
            await query.answer(
                "Routes worth 1 point cannot have partial zone points.",
                show_alert=True,
            )
            return ADDROUTE_PHOTOS
        await query.answer()
        await _render_screen(
            update,
            context,
            f"🔶 How many partial (Zone) points should this route award? "
            f"(Enter 1 to {points - 1}, or 'none' to skip):",
            reply_markup=_addroute_zone_keyboard(),
        )
        return ADDROUTE_ZONE

    if data == "addroute:done":
        await query.answer("Publishing route...")
        if query.message:
            return await _finalize_addroute(query.message, update, context)
        _clear_conversation_data(context)
        return ConversationHandler.END

    await query.answer("Invalid action.", show_alert=True)
    return ADDROUTE_PHOTOS


# ---------------------------------------------------------------------------
# Unified Route Editing (/editroute) for Routesetters and Admins
# ---------------------------------------------------------------------------


def _format_editroute_menu_text(
    route: Route, store: Optional[LeagueStore] = None
) -> str:
    if route.points <= 1:
        zone_str = "Not available (1-point route)"
    elif route.zone_points is not None:
        zone_str = f"{route.zone_points} pts"
    else:
        zone_str = "None"

    creator = _format_route_creator(route, store=store)
    creator_line = f"• Added by: {creator}\n" if creator else ""

    return (
        f"✏️ Editing Route #{route.id}\n"
        f"• Name: {route.name}\n"
        f"• Category: {route.category or 'Uncategorized'}\n"
        f"• Points (Top): {route.points} pts\n"
        f"• Zone Points: {zone_str}\n"
        f"{creator_line}"
        f"• Active Time: {_format_route_duration(route)}\n"
        f"• Pictures: {route.photo_count}\n"
        f"• Status: {'Active' if route.active else 'Inactive (archived)'}\n\n"
        "Select a field below to add or modify, or tap Done Editing ✅:"
    )


def _editroute_menu_keyboard(route: Route, *, is_admin: bool) -> InlineKeyboardMarkup:
    row2 = [InlineKeyboardButton("🏆 Points", callback_data="editroute:field:points")]
    if route.points > 1:
        row2.append(
            InlineKeyboardButton("🔶 Zone Points", callback_data="editroute:field:zone")
        )

    row3 = [InlineKeyboardButton("📸 Add Pictures", callback_data="editroute:field:photos")]
    if route.photo_count > 0:
        row3.append(
            InlineKeyboardButton("🗑️ Clear Pictures", callback_data="editroute:clearphotos")
        )

    toggle_label = "🔄 Deactivate Route" if route.active else "🔄 Activate Route"
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton("✏️ Name", callback_data="editroute:field:name"),
            InlineKeyboardButton("📍 Category", callback_data="editroute:field:category"),
        ],
        row2,
        [InlineKeyboardButton("⏱️ Active Time", callback_data="editroute:field:duration")],
        row3,
        [InlineKeyboardButton(toggle_label, callback_data="editroute:toggle")],
    ]
    if is_admin:
        rows.append([InlineKeyboardButton("🗑️ Delete Route", callback_data="editroute:delete")])
    rows.append(
        [
            InlineKeyboardButton("✅ Done Editing", callback_data="editroute:done"),
            InlineKeyboardButton("Cancel ❌", callback_data="editroute:cancel"),
        ]
    )
    return InlineKeyboardMarkup(rows)


async def _send_editroute_menu(
    message: Any,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    route_id: int,
    *,
    banner: str = "",
) -> int:
    store = _store(context)
    route = store.get_route(route_id)
    if route is None:
        _clear_conversation_data(context)
        await _render_screen(
            update,
            context,
            f"Route #{route_id} not found.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END
    context.user_data["editroute_id"] = route.id
    body = _format_editroute_menu_text(route, store=store)
    text = f"{banner}\n\n{body}" if banner else body
    await _render_screen(
        update,
        context,
        text,
        reply_markup=_editroute_menu_keyboard(route, is_admin=_is_admin(update)),
    )
    return EDITROUTE_MENU


async def start_editroute_picker(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Display an inline route picker for /editroute when no route_id is given."""
    _clear_conversation_data(context)
    all_routes = _store(context).list_routes(active_only=False)
    if not all_routes:
        await _render_screen(
            update,
            context,
            "No routes have been published yet.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    kb = [
        [
            InlineKeyboardButton(
                f"#{r.id} {r.name} ({r.points} pts · {'Active' if r.active else 'Inactive'})",
                callback_data=f"editroute:pick:{r.id}",
            )
        ]
        for r in all_routes[:25]
    ]
    kb.append([InlineKeyboardButton("Cancel ❌", callback_data="editroute:cancel")])
    await _render_screen(
        update,
        context,
        "✏️ Select a route to edit (or reply with the route ID, or /cancel):",
        reply_markup=InlineKeyboardMarkup(kb),
    )
    return EDITROUTE_SELECT


async def edit_route_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Start /editroute [route_id] for routesetters and admins."""
    if not update.effective_message:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await _render_screen(
            update,
            context,
            "Routesetter or admin access required.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    if not context.args:
        return await start_editroute_picker(update, context)

    if len(context.args) != 1:
        await _render_screen(
            update,
            context,
            "Usage: /editroute [route_id]",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    route_id = _parse_positive_int(context.args[0], strip_hash=True)
    if route_id is None:
        await _render_screen(
            update,
            context,
            "Usage: /editroute [route_id]",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    _clear_conversation_data(context)
    return await _send_editroute_menu(update.effective_message, update, context, route_id)


async def editroute_select_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle route selection button in EDITROUTE_SELECT."""
    query = update.callback_query
    if not query or not query.message:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END

    data = query.data or ""
    if data == "editroute:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END

    parts = data.split(":")
    route_id = _parse_positive_int(parts[2]) if len(parts) == 3 else None
    if route_id is None:
        await query.answer("Invalid route ID.", show_alert=True)
        return ConversationHandler.END

    await query.answer()
    return await _send_editroute_menu(query.message, update, context, route_id)


async def editroute_select_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle typed route number in EDITROUTE_SELECT."""
    if not update.effective_message:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        _clear_conversation_data(context)
        await _render_screen(
            update,
            context,
            "Routesetter or admin access required.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END

    route_id = _parse_positive_int(update.effective_message.text or "", strip_hash=True)
    if route_id is None:
        await _render_screen(
            update,
            context,
            "Please reply with a valid numeric route ID (e.g. 1), or /cancel.",
            reply_markup=_nav_markup(cancel_cb="editroute:cancel"),
        )
        return EDITROUTE_SELECT
    return await _send_editroute_menu(update.effective_message, update, context, route_id)


async def editroute_substate_nav_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle Back or Cancel buttons from /editroute text sub-states."""
    query = update.callback_query
    if not query or not query.message:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END
    route_id = int(context.user_data.get("editroute_id") or 0)
    data = query.data or ""
    if data == "editroute:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END
    if data == "editroute:back":
        await query.answer()
        return await _send_editroute_menu(query.message, update, context, route_id)
    await query.answer("Invalid option.", show_alert=True)
    return EDITROUTE_MENU


async def editroute_menu_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle field and action buttons on the Edit Route Dashboard."""
    query = update.callback_query
    if not query or not query.message:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END

    route_id = int(context.user_data.get("editroute_id") or 0)
    store = _store(context)
    route = store.get_route(route_id)
    if route is None:
        _clear_conversation_data(context)
        await query.answer("Route not found.", show_alert=True)
        return ConversationHandler.END

    data = query.data or ""
    if data == "editroute:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END

    if data == "editroute:done":
        _clear_conversation_data(context)
        await query.answer("Finished editing.")
        await _render_screen(
            update,
            context,
            f"✅ Finished editing Route #{route.id} ('{route.name}').",
            reply_markup=_menu_button_markup(),
            track=False,
        )
        return ConversationHandler.END

    if data == "editroute:toggle":
        was_expired = (
            not route.active
            and route.expires_at is not None
            and route.expires_at
            <= dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        )
        updated = store.update_route(route.id, active=not route.active)
        state_str = "reactivated" if (updated and updated.active) else "deactivated"
        _log_action(
            update,
            context,
            "edit_route",
            target_type="route",
            target_id=route.id,
            details=f"Route #{route.id} ('{route.name}') {state_str}",
        )
        await query.answer(f"Route #{route.id} {state_str}.")
        note = (
            " (previous expiration had passed, so active time is now Permanent — use ⏱️ Active Time to set a limit)"
            if (was_expired and updated and updated.active)
            else ""
        )
        return await _send_editroute_menu(
            query.message,
            update,
            context,
            route.id,
            banner=f"Route #{route.id} ('{route.name}') has been {state_str}{note}.",
        )

    if data == "editroute:delete":
        if not _is_admin(update):
            await query.answer(
                "Only admins can permanently delete routes. Routesetters can deactivate them instead.",
                show_alert=True,
            )
            return EDITROUTE_MENU
        await query.answer()
        details = store.get_route_details(route.id) or {}
        tops_cnt = int(details.get("completions_count", 0))
        zones_cnt = int(details.get("zones_count", 0))
        pend_cnt = int(details.get("pending_count", 0))
        impact_parts: list[str] = []
        if tops_cnt:
            impact_parts.append(f"{tops_cnt} top(s)")
        if zones_cnt:
            impact_parts.append(f"{zones_cnt} zone(s)")
        if pend_cnt:
            impact_parts.append(f"{pend_cnt} pending submission(s)")
        impact_line = (
            f"\nAffected records: {', '.join(impact_parts)}.\n"
            if impact_parts
            else "\n"
        )
        await _render_screen(
            update,
            context,
            f"⚠️ Permanently delete Route #{route.id} ('{route.name}')?\n"
            f"{impact_line}"
            "This will permanently delete the route and revert everything related to it "
            "(all submissions, awarded points, zones, streaks, and bonuses).\n"
            "Use Deactivate instead if you want to archive the route while keeping past points.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "Confirm Delete 🗑️", callback_data="editroute:delete_confirm"
                        ),
                        InlineKeyboardButton("⬅️ Back", callback_data="editroute:delete_back"),
                    ],
                    [InlineKeyboardButton("Cancel ❌", callback_data="editroute:cancel")],
                ]
            ),
        )
        return EDITROUTE_DELETE_CONFIRM

    if data == "editroute:clearphotos":
        removed = store.clear_route_photos(route.id)
        _log_action(
            update,
            context,
            "edit_route",
            target_type="route",
            target_id=route.id,
            details=f"Cleared {removed} picture(s) from Route #{route.id}",
        )
        await query.answer("Pictures cleared.")
        return await _send_editroute_menu(
            query.message,
            update,
            context,
            route.id,
            banner=f"🗑️ Removed {removed} picture(s) from Route #{route.id} ('{route.name}').",
        )

    if data == "editroute:field:duration":
        await query.answer()
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"⏱️ Default ({DEFAULT_ROUTE_ACTIVE_DAYS} days)",
                        callback_data="editroute:dur:default",
                    ),
                    InlineKeyboardButton(
                        "♾️ Make Permanent", callback_data="editroute:dur:permanent"
                    ),
                ],
                _nav_row(back_cb="editroute:back", cancel_cb="editroute:cancel"),
            ]
        )
        await _render_screen(
            update,
            context,
            f"⏱️ Edit active time for Route #{route.id} ('{route.name}')\n"
            f"Current: {_format_route_duration(route)}\n\n"
            f"Enter a number of days from now (1 to {MAX_ROUTE_ACTIVE_DAYS}), "
            "or tap a button below (or /cancel):",
            reply_markup=kb,
        )
        return EDITROUTE_DURATION

    if data == "editroute:field:name":
        await query.answer()
        await _render_screen(
            update,
            context,
            f"✏️ Send the new name for Route #{route.id} (current: '{route.name}'), or /cancel:",
            reply_markup=_nav_markup(back_cb="editroute:back", cancel_cb="editroute:cancel"),
        )
        return EDITROUTE_NAME

    if data == "editroute:field:category":
        await query.answer()
        kb = [
            [
                InlineKeyboardButton(ROUTE_CATEGORIES[0], callback_data="editroute:cat:0"),
                InlineKeyboardButton(ROUTE_CATEGORIES[1], callback_data="editroute:cat:1"),
            ],
            [
                InlineKeyboardButton(ROUTE_CATEGORIES[2], callback_data="editroute:cat:2"),
                InlineKeyboardButton(ROUTE_CATEGORIES[3], callback_data="editroute:cat:3"),
            ],
            _nav_row(back_cb="editroute:back", cancel_cb="editroute:cancel"),
        ]
        await _render_screen(
            update,
            context,
            f"📍 Choose or type the category for Route #{route.id} ('{route.name}'):",
            reply_markup=InlineKeyboardMarkup(kb),
        )
        return EDITROUTE_CATEGORY

    if data == "editroute:field:points":
        await query.answer()
        await _render_screen(
            update,
            context,
            f"🏆 Send the new top points for Route #{route.id} (positive integer, current: {route.points}), or /cancel:",
            reply_markup=_nav_markup(back_cb="editroute:back", cancel_cb="editroute:cancel"),
        )
        return EDITROUTE_POINTS

    if data == "editroute:field:zone":
        if route.points <= 1:
            await query.answer(
                "Routes worth 1 point cannot have partial zone points.",
                show_alert=True,
            )
            return EDITROUTE_MENU
        await query.answer()
        kb_rows: list[list[InlineKeyboardButton]] = []
        if route.zone_points is not None:
            kb_rows.append(
                [InlineKeyboardButton("🗑️ Clear Zone Points", callback_data="editroute:clearzone")]
            )
        kb_rows.append(_nav_row(back_cb="editroute:back", cancel_cb="editroute:cancel"))
        await _render_screen(
            update,
            context,
            f"🔶 Enter partial (Zone) points for Route #{route.id} ('{route.name}') "
            f"(1 to {route.points - 1}, or 'none' to clear), or /cancel:",
            reply_markup=InlineKeyboardMarkup(kb_rows),
        )
        return EDITROUTE_ZONE

    if data == "editroute:field:photos":
        await query.answer()
        context.user_data["editroute_photo_count"] = 0
        await _render_screen(
            update,
            context,
            f"📸 Send picture(s) to attach to Route #{route.id} ('{route.name}').\n"
            "Send /done (or tap Done Adding Pictures ✅) when finished, or /cancel.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("Done Adding Pictures ✅", callback_data="editroute:photos_done")],
                    _nav_row(back_cb="editroute:back", cancel_cb="editroute:cancel"),
                ]
            ),
        )
        return EDITROUTE_PHOTOS

    await query.answer("Invalid action.", show_alert=True)
    return EDITROUTE_MENU


async def editroute_done_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Finish /editroute via /done when in EDITROUTE_MENU."""
    route_id = context.user_data.get("editroute_id")
    route = _store(context).get_route(int(route_id)) if route_id else None
    _clear_conversation_data(context)
    if update.effective_message:
        label = f"Route #{route.id} ('{route.name}')" if route else "route"
        await _render_screen(
            update,
            context,
            f"✅ Finished editing {label}.",
            reply_markup=_menu_button_markup(),
            track=False,
        )
    return ConversationHandler.END


async def editroute_name_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Update route name and return to the Edit Route Dashboard."""
    if not update.effective_message:
        return ConversationHandler.END
    route_id = int(context.user_data.get("editroute_id") or 0)
    name = _sanitize_single_line(update.effective_message.text or "")
    if not name:
        await _render_screen(
            update,
            context,
            "Please enter a valid non-empty route name, or /cancel.",
            reply_markup=_nav_markup(back_cb="editroute:back", cancel_cb="editroute:cancel"),
        )
        return EDITROUTE_NAME
    updated = _store(context).update_route(route_id, name=name)
    if updated is None:
        _clear_conversation_data(context)
        await _render_screen(
            update, context, f"Route #{route_id} not found.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END
    _log_action(
        update,
        context,
        "edit_route",
        target_type="route",
        target_id=route_id,
        details=f"Route #{route_id} renamed to '{updated.name}'",
    )
    return await _send_editroute_menu(
        update.effective_message,
        update,
        context,
        route_id,
        banner=f"✅ Route #{route_id} name updated to '{updated.name}'.",
    )


async def editroute_category_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle inline category button selection, Back, or Cancel in EDITROUTE_CATEGORY."""
    query = update.callback_query
    if not query or not query.message:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END

    route_id = int(context.user_data.get("editroute_id") or 0)
    data = query.data or ""

    if data == "editroute:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END

    if data == "editroute:back":
        await query.answer()
        return await _send_editroute_menu(query.message, update, context, route_id)

    parts = data.split(":")
    try:
        cat = ROUTE_CATEGORIES[int(parts[2])]
    except (ValueError, IndexError):
        await query.answer("Invalid category.", show_alert=True)
        return EDITROUTE_CATEGORY

    updated = _store(context).update_route(route_id, category=cat)
    if updated is None:
        _clear_conversation_data(context)
        await query.answer("Route not found.", show_alert=True)
        return ConversationHandler.END
    _log_action(
        update,
        context,
        "edit_route",
        target_type="route",
        target_id=route_id,
        details=f"Route #{route_id} ('{updated.name}') category set to {cat}",
    )
    await query.answer(f"Category set to {cat}.")
    return await _send_editroute_menu(
        query.message,
        update,
        context,
        route_id,
        banner=f"Route #{route_id} ('{updated.name}') category set to {cat}.",
    )


async def editroute_category_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle typed category in EDITROUTE_CATEGORY."""
    if not update.effective_message:
        return ConversationHandler.END
    route_id = int(context.user_data.get("editroute_id") or 0)
    raw = (update.effective_message.text or "").strip()
    category: Optional[str] = None
    if raw.isascii() and raw.isdigit():
        idx = int(raw) - 1
        if 0 <= idx < len(ROUTE_CATEGORIES):
            category = ROUTE_CATEGORIES[idx]
    else:
        category = normalize_route_category(raw)

    if category is None:
        kb = [
            [
                InlineKeyboardButton(ROUTE_CATEGORIES[0], callback_data="editroute:cat:0"),
                InlineKeyboardButton(ROUTE_CATEGORIES[1], callback_data="editroute:cat:1"),
            ],
            [
                InlineKeyboardButton(ROUTE_CATEGORIES[2], callback_data="editroute:cat:2"),
                InlineKeyboardButton(ROUTE_CATEGORIES[3], callback_data="editroute:cat:3"),
            ],
            _nav_row(back_cb="editroute:back", cancel_cb="editroute:cancel"),
        ]
        await _render_screen(
            update,
            context,
            f"Please choose one of: {', '.join(ROUTE_CATEGORIES)}, or /cancel.",
            reply_markup=InlineKeyboardMarkup(kb),
        )
        return EDITROUTE_CATEGORY

    updated = _store(context).update_route(route_id, category=category)
    if updated is None:
        _clear_conversation_data(context)
        await _render_screen(
            update, context, f"Route #{route_id} not found.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END
    _log_action(
        update,
        context,
        "edit_route",
        target_type="route",
        target_id=route_id,
        details=f"Route #{route_id} ('{updated.name}') category set to {category}",
    )
    return await _send_editroute_menu(
        update.effective_message,
        update,
        context,
        route_id,
        banner=f"Route #{route_id} ('{updated.name}') category set to {category}.",
    )


async def editroute_points_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Update route top points (auto-clearing zone points if points <= zone_points)."""
    if not update.effective_message:
        return ConversationHandler.END
    route_id = int(context.user_data.get("editroute_id") or 0)
    pts = _parse_positive_int(update.effective_message.text or "")
    if pts is None:
        await _render_screen(
            update,
            context,
            "Please enter a valid positive whole number for points (e.g. 20), or /cancel.",
            reply_markup=_nav_markup(back_cb="editroute:back", cancel_cb="editroute:cancel"),
        )
        return EDITROUTE_POINTS

    store = _store(context)
    old_route = store.get_route(route_id)
    if old_route is None:
        _clear_conversation_data(context)
        await _render_screen(
            update, context, f"Route #{route_id} not found.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END

    had_zone = old_route.zone_points is not None
    updated = store.update_route(route_id, points=pts)
    _log_action(
        update,
        context,
        "edit_route",
        target_type="route",
        target_id=route_id,
        details=f"Route #{route_id} ('{old_route.name}') points set to {pts}",
    )
    zone_cleared_note = (
        " (zone points cleared because top points are now <= previous zone points)"
        if (had_zone and updated and updated.zone_points is None)
        else ""
    )
    return await _send_editroute_menu(
        update.effective_message,
        update,
        context,
        route_id,
        banner=f"✅ Route #{route_id} ('{old_route.name}') points set to {pts} pts{zone_cleared_note}.",
    )


async def editroute_duration_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle Default, Permanent, Back, or Cancel buttons in EDITROUTE_DURATION."""
    query = update.callback_query
    if not query or not query.message:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END

    route_id = int(context.user_data.get("editroute_id") or 0)
    data = query.data or ""

    if data == "editroute:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END

    if data == "editroute:back":
        await query.answer()
        return await _send_editroute_menu(query.message, update, context, route_id)

    store = _store(context)
    if data == "editroute:dur:default":
        updated = store.update_route(route_id, active_days=DEFAULT_ROUTE_ACTIVE_DAYS)
        if updated is None:
            _clear_conversation_data(context)
            await query.answer("Route not found.", show_alert=True)
            return ConversationHandler.END
        _log_action(
            update,
            context,
            "edit_route",
            target_type="route",
            target_id=route_id,
            details=f"Route #{route_id} ('{updated.name}') active time set to {DEFAULT_ROUTE_ACTIVE_DAYS} days",
        )
        await query.answer(f"Active time set to {DEFAULT_ROUTE_ACTIVE_DAYS} days.")
        inactive_note = (
            " (Route is currently Inactive — tap 🔄 Activate Route if you want it active now.)"
            if not updated.active
            else ""
        )
        return await _send_editroute_menu(
            query.message,
            update,
            context,
            route_id,
            banner=(
                f"⏱️ Route #{route_id} ('{updated.name}') active time set to "
                f"{DEFAULT_ROUTE_ACTIVE_DAYS} days ({_format_route_duration(updated)}).{inactive_note}"
            ),
        )

    if data == "editroute:dur:permanent":
        updated = store.update_route(route_id, active_days=None)
        if updated is None:
            _clear_conversation_data(context)
            await query.answer("Route not found.", show_alert=True)
            return ConversationHandler.END
        _log_action(
            update,
            context,
            "edit_route",
            target_type="route",
            target_id=route_id,
            details=f"Route #{route_id} ('{updated.name}') active time set to Permanent",
        )
        await query.answer("Route set to Permanent.")
        inactive_note = (
            " (Route is currently Inactive — tap 🔄 Activate Route if you want it active now.)"
            if not updated.active
            else ""
        )
        return await _send_editroute_menu(
            query.message,
            update,
            context,
            route_id,
            banner=f"♾️ Route #{route_id} ('{updated.name}') is now set to Permanent.{inactive_note}",
        )

    await query.answer("Invalid option.", show_alert=True)
    return EDITROUTE_DURATION


async def editroute_duration_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Validate and update route active time in EDITROUTE_DURATION."""
    if not update.effective_message:
        return ConversationHandler.END
    route_id = int(context.user_data.get("editroute_id") or 0)
    raw = (update.effective_message.text or "").strip().lower()
    store = _store(context)

    if raw in {"permanent", "perm", "forever", "none", "infinite", "inf"}:
        updated = store.update_route(route_id, active_days=None)
        if updated is None:
            _clear_conversation_data(context)
            await _render_screen(
                update, context, f"Route #{route_id} not found.", reply_markup=_menu_button_markup()
            )
            return ConversationHandler.END
        _log_action(
            update,
            context,
            "edit_route",
            target_type="route",
            target_id=route_id,
            details=f"Route #{route_id} ('{updated.name}') active time set to Permanent",
        )
        inactive_note = (
            " (Route is currently Inactive — tap 🔄 Activate Route if you want it active now.)"
            if not updated.active
            else ""
        )
        return await _send_editroute_menu(
            update.effective_message,
            update,
            context,
            route_id,
            banner=f"♾️ Route #{route_id} ('{updated.name}') is now set to Permanent.{inactive_note}",
        )

    if raw == "default":
        days: Optional[int] = DEFAULT_ROUTE_ACTIVE_DAYS
    else:
        days = _parse_positive_int(raw)

    if days is None or days > MAX_ROUTE_ACTIVE_DAYS:
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"⏱️ Default ({DEFAULT_ROUTE_ACTIVE_DAYS} days)",
                        callback_data="editroute:dur:default",
                    ),
                    InlineKeyboardButton(
                        "♾️ Make Permanent", callback_data="editroute:dur:permanent"
                    ),
                ],
                _nav_row(back_cb="editroute:back", cancel_cb="editroute:cancel"),
            ]
        )
        await _render_screen(
            update,
            context,
            f"Please enter a valid number of days (1 to {MAX_ROUTE_ACTIVE_DAYS}), "
            f"'default' ({DEFAULT_ROUTE_ACTIVE_DAYS} days), or 'permanent', or /cancel.",
            reply_markup=kb,
        )
        return EDITROUTE_DURATION

    updated = store.update_route(route_id, active_days=days)
    if updated is None:
        _clear_conversation_data(context)
        await _render_screen(
            update, context, f"Route #{route_id} not found.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END
    day_word = "day" if days == 1 else "days"
    _log_action(
        update,
        context,
        "edit_route",
        target_type="route",
        target_id=route_id,
        details=f"Route #{route_id} ('{updated.name}') active time set to {days} {day_word}",
    )
    inactive_note = (
        " (Route is currently Inactive — tap 🔄 Activate Route if you want it active now.)"
        if not updated.active
        else ""
    )
    return await _send_editroute_menu(
        update.effective_message,
        update,
        context,
        route_id,
        banner=(
            f"⏱️ Route #{route_id} ('{updated.name}') active time set to {days} {day_word} "
            f"({_format_route_duration(updated)}).{inactive_note}"
        ),
    )


async def editroute_delete_confirm_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Confirm, go back, or cancel permanent route deletion (Admins only)."""
    query = update.callback_query
    if not query or not query.message:
        return ConversationHandler.END
    if not _is_admin(update):
        await query.answer("Admin access required.", show_alert=True)
        return ConversationHandler.END

    route_id = int(context.user_data.get("editroute_id") or 0)
    data = query.data or ""

    if data == "editroute:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END

    if data == "editroute:delete_back":
        await query.answer()
        return await _send_editroute_menu(query.message, update, context, route_id)

    if data == "editroute:delete_confirm":
        _clear_conversation_data(context)
        deleted_info = _store(context).delete_route(route_id)
        if deleted_info is None:
            await query.answer("Route not found.", show_alert=True)
            await _render_screen(
                update,
                context,
                f"Route #{route_id} not found.",
                reply_markup=_menu_button_markup(),
            )
            return ConversationHandler.END
        deleted_route: Route = deleted_info["route"]
        deleted_subs: int = int(deleted_info["deleted_submissions"])
        for row in deleted_info["admin_messages"]:
            try:
                await context.bot.edit_message_reply_markup(
                    chat_id=int(row["chat_id"]),
                    message_id=int(row["message_id"]),
                    reply_markup=None,
                )
            except Exception:
                pass
        _log_action(
            update,
            context,
            "delete_route",
            target_type="route",
            target_id=deleted_route.id,
            details=(
                f"Deleted Route #{deleted_route.id} ('{deleted_route.name}', "
                f"{deleted_route.points} pts, {deleted_subs} submission(s) reverted)"
            ),
        )
        await query.answer("Route deleted.")
        await _render_screen(
            update,
            context,
            f"🗑️ Permanently deleted Route #{deleted_route.id} ('{deleted_route.name}') "
            f"and reverted all associated data ({deleted_subs} submission(s)).",
            reply_markup=_menu_button_markup(),
            track=False,
        )
        return ConversationHandler.END

    await query.answer("Invalid action.", show_alert=True)
    return EDITROUTE_DELETE_CONFIRM


async def editroute_zone_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Handle Clear Zone Points, Back, or Cancel buttons in EDITROUTE_ZONE."""
    query = update.callback_query
    if not query or not query.message:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END

    route_id = int(context.user_data.get("editroute_id") or 0)
    data = query.data or ""

    if data == "editroute:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END

    if data == "editroute:back":
        await query.answer()
        return await _send_editroute_menu(query.message, update, context, route_id)

    if data == "editroute:clearzone":
        updated = _store(context).update_route(route_id, zone_points=None)
        banner = ""
        if updated:
            _log_action(
                update,
                context,
                "edit_route",
                target_type="route",
                target_id=route_id,
                details=f"Route #{route_id} ('{updated.name}') zone points cleared",
            )
            banner = f"Route #{route_id} ('{updated.name}') zone points cleared."
        await query.answer("Zone points cleared.")
        return await _send_editroute_menu(
            query.message, update, context, route_id, banner=banner
        )

    await query.answer("Invalid option.", show_alert=True)
    return EDITROUTE_ZONE


async def editroute_zone_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Validate and update route partial zone points in EDITROUTE_ZONE."""
    if not update.effective_message:
        return ConversationHandler.END
    route_id = int(context.user_data.get("editroute_id") or 0)
    store = _store(context)
    route = store.get_route(route_id)
    if route is None:
        _clear_conversation_data(context)
        await _render_screen(
            update, context, f"Route #{route_id} not found.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END

    if route.points <= 1:
        return await _send_editroute_menu(
            update.effective_message,
            update,
            context,
            route_id,
            banner="Routes worth 1 point cannot have partial zone points.",
        )

    raw = (update.effective_message.text or "").strip().lower()
    if raw in {"none", "off", "0", "clear", "skip"}:
        store.update_route(route_id, zone_points=None)
        _log_action(
            update,
            context,
            "edit_route",
            target_type="route",
            target_id=route_id,
            details=f"Route #{route_id} ('{route.name}') zone points cleared",
        )
        return await _send_editroute_menu(
            update.effective_message,
            update,
            context,
            route_id,
            banner=f"Route #{route_id} ('{route.name}') zone points cleared.",
        )

    z_pts = _parse_positive_int(raw)
    if z_pts is None or z_pts >= route.points:
        kb_rows: list[list[InlineKeyboardButton]] = []
        if route.zone_points is not None:
            kb_rows.append(
                [InlineKeyboardButton("🗑️ Clear Zone Points", callback_data="editroute:clearzone")]
            )
        kb_rows.append(_nav_row(back_cb="editroute:back", cancel_cb="editroute:cancel"))
        await _render_screen(
            update,
            context,
            f"Zone points for Route #{route_id} must be between 1 and {route.points - 1} (or 'none'), or /cancel.",
            reply_markup=InlineKeyboardMarkup(kb_rows),
        )
        return EDITROUTE_ZONE

    store.update_route(route_id, zone_points=z_pts)
    _log_action(
        update,
        context,
        "edit_route",
        target_type="route",
        target_id=route_id,
        details=f"Route #{route_id} ('{route.name}') zone points set to {z_pts}",
    )
    return await _send_editroute_menu(
        update.effective_message,
        update,
        context,
        route_id,
        banner=f"Route #{route_id} ('{route.name}') zone points set to {z_pts} pts.",
    )


async def editroute_zone_non_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Prompt for valid numeric zone points in EDITROUTE_ZONE."""
    if update.effective_message:
        route_id = int(context.user_data.get("editroute_id") or 0)
        route = _store(context).get_route(route_id)
        if route is None or route.points <= 1:
            return await _send_editroute_menu(
                update.effective_message,
                update,
                context,
                route_id,
                banner="Routes worth 1 point cannot have partial zone points.",
            )
        kb_rows: list[list[InlineKeyboardButton]] = []
        if route.zone_points is not None:
            kb_rows.append(
                [InlineKeyboardButton("🗑️ Clear Zone Points", callback_data="editroute:clearzone")]
            )
        kb_rows.append(_nav_row(back_cb="editroute:back", cancel_cb="editroute:cancel"))
        await _render_screen(
            update,
            context,
            f"Please enter a whole number between 1 and {route.points - 1} (or 'none'), or /cancel.",
            reply_markup=InlineKeyboardMarkup(kb_rows),
        )
    return EDITROUTE_ZONE


async def editroute_receive_photo(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Attach an uploaded picture to the route during EDITROUTE_PHOTOS."""
    if not update.effective_message:
        return ConversationHandler.END
    route_id = context.user_data.get("editroute_id")
    if route_id is None:
        await _render_screen(
            update,
            context,
            "Edit session expired. Please run /editroute again.",
            reply_markup=_menu_button_markup(),
        )
        return ConversationHandler.END
    photos_kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Done Adding Pictures ✅", callback_data="editroute:photos_done")],
            _nav_row(back_cb="editroute:back", cancel_cb="editroute:cancel"),
        ]
    )
    photo_info = _extract_photo_info(update.effective_message)
    if photo_info is None:
        await _render_screen(
            update,
            context,
            "Please send a picture (photo), or send /done when finished, or /cancel.",
            reply_markup=photos_kb,
        )
        return EDITROUTE_PHOTOS
    file_id, media_type = photo_info
    store = _store(context)
    store.add_route_photo(int(route_id), file_id, media_type=media_type)
    added = int(context.user_data.get("editroute_photo_count", 0)) + 1
    context.user_data["editroute_photo_count"] = added
    total = len(store.get_route_photos(int(route_id)))
    await _render_screen(
        update,
        context,
        f"📸 Picture added (#{added} in this batch, {total} total). Send more or /done.",
        reply_markup=photos_kb,
    )
    return EDITROUTE_PHOTOS


async def editroute_photos_done(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Finish adding pictures via /done and return to the Edit Route Dashboard."""
    route_id = int(context.user_data.get("editroute_id") or 0)
    added = int(context.user_data.pop("editroute_photo_count", 0))
    if added > 0:
        _log_action(
            update,
            context,
            "edit_route",
            target_type="route",
            target_id=route_id,
            details=f"Added {added} picture(s) to Route #{route_id}",
        )
    if update.effective_message:
        return await _send_editroute_menu(
            update.effective_message,
            update,
            context,
            route_id,
            banner=f"Finished adding {added} picture(s) to Route #{route_id}.",
        )
    return ConversationHandler.END


async def editroute_photos_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    """Finish adding pictures, go back, or cancel via inline button in EDITROUTE_PHOTOS."""
    query = update.callback_query
    if not query or not query.message:
        return ConversationHandler.END
    if not _can_manage_routes(update, context):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return ConversationHandler.END
    route_id = int(context.user_data.get("editroute_id") or 0)
    data = query.data or ""
    if data == "editroute:cancel":
        _clear_conversation_data(context)
        await query.answer("Cancelled.")
        await _render_screen(
            update, context, "Cancelled.", reply_markup=_menu_button_markup()
        )
        return ConversationHandler.END
    added = int(context.user_data.pop("editroute_photo_count", 0))
    if added > 0:
        _log_action(
            update,
            context,
            "edit_route",
            target_type="route",
            target_id=route_id,
            details=f"Added {added} picture(s) to Route #{route_id}",
        )
    await query.answer("Done adding pictures." if data == "editroute:photos_done" else "")
    banner = (
        f"Finished adding {added} picture(s) to Route #{route_id}."
        if (data == "editroute:photos_done" or added > 0)
        else ""
    )
    return await _send_editroute_menu(
        query.message, update, context, route_id, banner=banner
    )


async def stale_addroute_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Clear expired conversation inline keyboards when pressed outside an active session."""
    query = update.callback_query
    if not query:
        return
    data = query.data or ""
    if data.startswith(("addroute:", "editroute:", "addchal:", "editchal:")) and not _can_manage_routes(
        update, context
    ):
        await query.answer("Routesetter or admin access required.", show_alert=True)
        return
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    await query.answer("This prompt has expired. Please run the command again.", show_alert=True)
