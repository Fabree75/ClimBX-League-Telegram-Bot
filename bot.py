"""ClimbX League Telegram bot entrypoint, application wiring, and compatibility facade.

Run with:
    python bot.py

The bot stores registration, routes, and video proof submissions in SQLite.
Telegram video file IDs are stored instead of downloading student videos.
"""

from __future__ import annotations

import asyncio
import logging
import os
import warnings
from pathlib import Path

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)
from telegram.warnings import PTBUserWarning

from common import (
    ADDCHALLENGE_DESCRIPTION,
    ADDCHALLENGE_NAME,
    ADDCHALLENGE_PHOTOS,
    ADDCHALLENGE_POINTS,
    ADDROUTE_CATEGORY,
    ADDROUTE_DURATION,
    ADDROUTE_NAME,
    ADDROUTE_PHOTOS,
    ADDROUTE_POINTS,
    ADDROUTE_ZONE,
    ADDROUTESETTER_INPUT,
    ADJUSTPOINTS_DELTA,
    ADJUSTPOINTS_REASON,
    ADJUSTPOINTS_USER,
    CHALLENGE_REVIEW_REJECT_REASON,
    CLIMBING_LEVEL_PRESETS,
    CREATEDUO_NAME,
    DEFAULT_DUO_WEEKLY_BONUS_POINTS,
    DEFAULT_HOLIDAY_CLIMB_POINTS,
    DEFAULT_ROUTE_ACTIVE_DAYS,
    DEFAULT_STREAK_BASE_POINTS,
    EDITCHALLENGE_DELETE_CONFIRM,
    EDITCHALLENGE_DESCRIPTION,
    EDITCHALLENGE_MENU,
    EDITCHALLENGE_NAME,
    EDITCHALLENGE_PHOTOS,
    EDITCHALLENGE_POINTS,
    EDITCHALLENGE_SELECT,
    EDITPROFILE_ARKOSE,
    EDITPROFILE_CONFIRM,
    EDITPROFILE_EMAIL,
    EDITPROFILE_LEVEL,
    EDITPROFILE_MENU,
    EDITPROFILE_NAME,
    EDITPROFILE_PRIVACY,
    EDITPROFILE_USERNAME,
    EDITROUTE_CATEGORY,
    EDITROUTE_DELETE_CONFIRM,
    EDITROUTE_DURATION,
    EDITROUTE_MENU,
    EDITROUTE_NAME,
    EDITROUTE_PHOTOS,
    EDITROUTE_POINTS,
    EDITROUTE_SELECT,
    EDITROUTE_ZONE,
    FOUR_DAY_PERIOD_SECONDS,
    GUI_PROMPT_INPUT,
    HOLIDAY_REVIEW_REJECT_REASON,
    LEAVEDUO_CONFIRM,
    MAX_MEDIA_GROUP_SIZE,
    MAX_ROUTE_ACTIVE_DAYS,
    MAX_TELEGRAM_CAPTION_LENGTH,
    MAX_TELEGRAM_MESSAGE_LENGTH,
    MSG_COMMAND_FILTER,
    REGISTER_ARKOSE,
    REGISTER_CONFIRM,
    REGISTER_EMAIL,
    REGISTER_LEVEL,
    REGISTER_NAME,
    REGISTER_USERNAME,
    REVIEW_REJECT_REASON,
    ROUTE_CATEGORIES,
    SAFE_MESSAGE_CHUNK_LENGTH,
    SQLITE_MAX_INT,
    SUBMIT_CHALLENGE,
    SUBMIT_CHALLENGE_PROOF,
    SUBMIT_HOLIDAY_PROOF,
    SUBMIT_PROOF,
    SUBMIT_ROUTE,
    WEEK_PERIOD_SECONDS,
    _admin_ids,
    _can_manage_routes,
    _clear_conversation_data,
    _compute_competition_ranks,
    _extract_command_and_args,
    _extract_photo_info,
    _extract_video_info,
    _is_admin,
    _is_registered,
    _is_routesetter,
    _is_valid_email,
    _log_action,
    _menu_button_markup,
    _nav_markup,
    _nav_row,
    _non_text_prompt,
    _parse_positive_int,
    _reply_chunked,
    _sanitize_single_line,
    _send_role_menus,
    _store,
    _with_menu_button,
    normalize_route_category,
)
from handlers.challenges import (
    add_challenge_caption_entry,
    add_challenge_entry,
    addchallenge_description_skip,
    addchallenge_description_text,
    addchallenge_name,
    addchallenge_name_callback,
    addchallenge_photos_callback,
    addchallenge_photos_done,
    addchallenge_photos_non_image,
    addchallenge_points,
    addchallenge_points_callback,
    addchallenge_receive_photo,
    all_challenge_submissions_cmd,
    challenge_info_cmd,
    challenge_review_callback,
    challenge_review_cancel_reason_callback,
    challenge_review_prompt_entry_callback,
    challenge_review_reject_reason_text,
    challenge_view_callback,
    challenges_cmd,
    edit_challenge_entry,
    editchallenge_delete_confirm_callback,
    editchallenge_description_callback,
    editchallenge_description_text,
    editchallenge_done_cmd,
    editchallenge_menu_callback,
    editchallenge_name_text,
    editchallenge_photos_callback,
    editchallenge_photos_done,
    editchallenge_points_text,
    editchallenge_receive_photo,
    editchallenge_select_callback,
    editchallenge_select_text,
    editchallenge_substate_nav_callback,
    receive_challenge_proof,
    reopen_challenge_submission_cmd,
    review_challenge_cmd,
    submit_challenge_entry_callback,
    submit_challenge_noproof_callback,
    submit_challenge_noproof_cmd,
    submit_challenge_select_callback,
    submit_challenge_select_text,
    submit_challenge_start,
    view_challenge_submission_cmd,
    withdraw_challenge_cmd,
)
from handlers.duos import (
    create_duo_entry,
    createduo_cancel_callback,
    createduo_name_text,
    duo_info_cmd,
    duo_view_callback,
    duoreq_callback,
    duos_cmd,
    join_duo_cmd,
    leave_duo_entry,
    leaveduo_confirm_callback,
)
from handlers.general import (
    addroutesetter_cmd,
    addroutesetter_pick_callback,
    addroutesetter_text,
    adjustpoints_cmd,
    adjustpoints_delta_callback,
    adjustpoints_delta_text,
    adjustpoints_reason_callback,
    adjustpoints_reason_text,
    adjustpoints_user_callback,
    adjustpoints_user_text,
    broadcast,
    cancel,
    cancel_idle,
    commands_command,
    export_results,
    gui_callback,
    gui_cancel_prompt_callback,
    gui_conversation_entry_callback,
    gui_prompt_input_text,
    holiday_mode_callback,
    holidaymode_cmd,
    leaderboard,
    logs_callback,
    logs_cmd,
    menu_command,
    profile,
    profile_view_callback,
    profiles_cmd,
    removeroutesetter_cmd,
    role_status,
    routesetter_callback,
    routesetters_cmd,
    rules_command,
    start,
)
from handlers.registration import (
    editprofile_arkose_text,
    editprofile_confirm_callback,
    editprofile_email_text,
    editprofile_level_text,
    editprofile_menu_callback,
    editprofile_name_text,
    editprofile_start,
    editprofile_username_text,
    register_arkose_callback,
    register_arkose_text,
    register_back_to_name,
    register_back_to_username,
    register_cancel_callback,
    register_confirm_callback,
    register_confirm_text,
    register_email,
    register_level_callback,
    register_level_text,
    register_name,
    register_skip_username,
    register_start,
    register_username,
    regreq_callback,
    regrequests_cmd,
    review_reg_request_cmd,
)
from handlers.routes import (
    add_route_caption_entry,
    add_route_entry,
    addroute_category_callback,
    addroute_category_text,
    addroute_duration_callback,
    addroute_duration_skip,
    addroute_duration_text,
    addroute_name,
    addroute_name_callback,
    addroute_photos_callback,
    addroute_photos_done,
    addroute_photos_non_image,
    addroute_points,
    addroute_points_callback,
    addroute_receive_photo,
    addroute_zone_callback,
    addroute_zone_non_text,
    addroute_zone_skip,
    addroute_zone_text,
    edit_route_entry,
    editroute_category_callback,
    editroute_category_text,
    editroute_delete_confirm_callback,
    editroute_done_cmd,
    editroute_duration_callback,
    editroute_duration_text,
    editroute_menu_callback,
    editroute_name_text,
    editroute_photos_callback,
    editroute_photos_done,
    editroute_points_text,
    editroute_receive_photo,
    editroute_select_callback,
    editroute_select_text,
    editroute_substate_nav_callback,
    editroute_zone_callback,
    editroute_zone_non_text,
    editroute_zone_text,
    route_info,
    route_view_callback,
    routes,
    stale_addroute_callback,
)
from handlers.submissions import (
    all_submissions_cmd,
    holiday_review_callback,
    holiday_review_cancel_reason_callback,
    holiday_review_prompt_entry_callback,
    holiday_review_reject_reason_text,
    pending,
    pending_callback,
    receive_holiday_proof,
    receive_proof,
    reopen_submission_cmd,
    review,
    review_callback,
    review_cancel_reason_callback,
    review_holiday_cmd,
    review_prompt_entry_callback,
    review_reject_reason_text,
    submit_holiday_cancel_callback,
    submit_holiday_start,
    submit_proof_nav_callback,
    submit_route_select_callback,
    submit_select_route,
    submit_start,
    view_submission,
    withdraw,
    withdraw_holiday_cmd,
    zone_review_cmd,
)
from store import Challenge, Duo, LeagueStore, Route

LOGGER = logging.getLogger(__name__)

__all__ = [
    "ADDROUTE_CATEGORY",
    "ADDROUTE_DURATION",
    "ADDROUTE_NAME",
    "ADDROUTE_PHOTOS",
    "ADDROUTE_POINTS",
    "ADDROUTE_ZONE",
    "DEFAULT_ROUTE_ACTIVE_DAYS",
    "EDITPROFILE_CONFIRM",
    "EDITPROFILE_EMAIL",
    "EDITPROFILE_MENU",
    "EDITPROFILE_NAME",
    "EDITPROFILE_USERNAME",
    "EDITROUTE_CATEGORY",
    "EDITROUTE_DELETE_CONFIRM",
    "EDITROUTE_DURATION",
    "EDITROUTE_MENU",
    "EDITROUTE_NAME",
    "EDITROUTE_PHOTOS",
    "EDITROUTE_POINTS",
    "EDITROUTE_SELECT",
    "EDITROUTE_ZONE",
    "GUI_PROMPT_INPUT",
    "Challenge",
    "LeagueStore",
    "MAX_MEDIA_GROUP_SIZE",
    "MAX_ROUTE_ACTIVE_DAYS",
    "MAX_TELEGRAM_CAPTION_LENGTH",
    "MAX_TELEGRAM_MESSAGE_LENGTH",
    "MSG_COMMAND_FILTER",
    "REGISTER_CONFIRM",
    "REGISTER_EMAIL",
    "REGISTER_NAME",
    "REGISTER_USERNAME",
    "REVIEW_REJECT_REASON",
    "ROUTE_CATEGORIES",
    "Route",
    "SAFE_MESSAGE_CHUNK_LENGTH",
    "SQLITE_MAX_INT",
    "SUBMIT_PROOF",
    "SUBMIT_ROUTE",
    "_admin_ids",
    "_can_manage_routes",
    "_clear_conversation_data",
    "_compute_competition_ranks",
    "_extract_command_and_args",
    "_extract_photo_info",
    "_extract_video_info",
    "_is_admin",
    "_is_registered",
    "_is_routesetter",
    "_is_valid_email",
    "_menu_button_markup",
    "_parse_positive_int",
    "_reply_chunked",
    "_sanitize_single_line",
    "_send_role_menus",
    "_store",
    "_with_menu_button",
    "build_application",
    "commands_command",
    "edit_route_entry",
    "editprofile_start",
    "main",
    "normalize_route_category",
    "receive_proof",
    "role_status",
    "routes",
    "rules_command",
]


async def _post_init(application: Application) -> None:
    commands = [
        BotCommand("menu", "Open interactive role-based GUI menus"),
        BotCommand("routes", "View climbing routes & categories"),
        BotCommand("route", "View full info & pictures of a route"),
        BotCommand("challenges", "View climbing challenges"),
        BotCommand("challenge", "View full info & pictures of a challenge"),
        BotCommand("duos", "View climbing duos (teams of 2)"),
        BotCommand("duo", "View full info & participants of a duo"),
        BotCommand("submit", "Submit video proof for a route"),
        BotCommand("submitchallenge", "Submit a challenge (video, photo, or without proof)"),
        BotCommand("submitholiday", "Submit holiday climb proof (when Holiday Mode is active)"),
        BotCommand("withdraw", "Withdraw a pending submission"),
        BotCommand("leaderboard", "View league rankings"),
        BotCommand("profile", "View your personal score and completed climbs"),
        BotCommand("profiles", "Browse & visit other climbers' profiles"),
        BotCommand("editprofile", "Edit your profile, level, Arkose link, or privacy"),
        BotCommand("register", "Join the league (@polytechnique.edu)"),
        BotCommand("role", "Check your role (Unregistered, Climber, Routesetter, Admin)"),
        BotCommand("rules", "View competition rules, points & bonus dynamics"),
        BotCommand("commands", "View available slash commands for your role"),
        BotCommand("cancel", "Cancel current action"),
    ]
    try:
        await application.bot.set_my_commands(commands)
    except Exception:
        LOGGER.warning("Could not set bot commands menu")


async def _post_shutdown(application: Application) -> None:
    store = application.bot_data.get("store")
    if isinstance(store, LeagueStore):
        store.close()


async def _error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    LOGGER.exception(
        "Unhandled exception while processing update %s", update, exc_info=context.error
    )
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "An unexpected error occurred. Please try again in a moment."
            )
        except Exception:
            pass


def build_application(
    token: str, database_path: str | Path = "climbx_league.sqlite3"
) -> Application:
    """Build and configure the ClimbX League Telegram Application and all handlers."""
    store = LeagueStore(database_path)
    image_filter = MSG_COMMAND_FILTER & (filters.PHOTO | filters.Document.IMAGE)
    addroute_caption_filter = image_filter & filters.CaptionRegex(r"^/addroute(@\w+)?(\s|$)")
    addchallenge_caption_filter = image_filter & filters.CaptionRegex(
        r"^/addchallenge(@\w+)?(\s|$)"
    )

    text_msg = MSG_COMMAND_FILTER & filters.TEXT & ~filters.COMMAND
    non_text_msg = MSG_COMMAND_FILTER & ~filters.TEXT & ~filters.COMMAND

    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r"If 'per_message=False'",
            category=PTBUserWarning,
        )
        conversation = ConversationHandler(
            entry_points=[
                CommandHandler("register", register_start, filters=MSG_COMMAND_FILTER),
                CommandHandler("editprofile", editprofile_start, filters=MSG_COMMAND_FILTER),
                CommandHandler("submit", submit_start, filters=MSG_COMMAND_FILTER),
                CommandHandler(
                    "submitchallenge", submit_challenge_start, filters=MSG_COMMAND_FILTER
                ),
                CommandHandler(
                    "submitholiday", submit_holiday_start, filters=MSG_COMMAND_FILTER
                ),
                CommandHandler("createduo", create_duo_entry, filters=MSG_COMMAND_FILTER),
                CommandHandler("leaveduo", leave_duo_entry, filters=MSG_COMMAND_FILTER),
                CommandHandler("adjustpoints", adjustpoints_cmd, filters=MSG_COMMAND_FILTER),
                CommandHandler("addroute", add_route_entry, filters=MSG_COMMAND_FILTER),
                MessageHandler(addroute_caption_filter, add_route_caption_entry),
                CommandHandler("editroute", edit_route_entry, filters=MSG_COMMAND_FILTER),
                CommandHandler("addchallenge", add_challenge_entry, filters=MSG_COMMAND_FILTER),
                MessageHandler(addchallenge_caption_filter, add_challenge_caption_entry),
                CommandHandler("editchallenge", edit_challenge_entry, filters=MSG_COMMAND_FILTER),
                CallbackQueryHandler(
                    submit_challenge_entry_callback,
                    pattern=r"^subchal:start:[0-9]+$",
                ),
                CallbackQueryHandler(
                    review_prompt_entry_callback,
                    pattern=r"^review:reject_reason:[0-9]+$",
                ),
                CallbackQueryHandler(
                    challenge_review_prompt_entry_callback,
                    pattern=r"^creview:reject_reason:[0-9]+$",
                ),
                CallbackQueryHandler(
                    holiday_review_prompt_entry_callback,
                    pattern=r"^hreview:reject_reason:[0-9]+$",
                ),
                CallbackQueryHandler(
                    gui_conversation_entry_callback,
                    pattern=r"^gui:cmd:(register|editprofile|submit|submitchallenge|submitholiday|createduo|leaveduo|addroute|editroute|addchallenge|editchallenge|addroutesetter|adjustpoints|broadcast)$",
                ),
            ],
            states={
                REGISTER_NAME: [
                    CallbackQueryHandler(register_cancel_callback, pattern=r"^reg:cancel$"),
                    MessageHandler(text_msg, register_name),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send your full name as text, or /cancel.",
                            REGISTER_NAME,
                            reply_markup=_nav_markup(cancel_cb="reg:cancel"),
                        ),
                    ),
                ],
                REGISTER_USERNAME: [
                    CallbackQueryHandler(
                        register_skip_username, pattern=r"^reg:skip_username$"
                    ),
                    CallbackQueryHandler(register_back_to_name, pattern=r"^reg:back$"),
                    CallbackQueryHandler(register_cancel_callback, pattern=r"^reg:cancel$"),
                    CommandHandler("skip", register_skip_username, filters=MSG_COMMAND_FILTER),
                    MessageHandler(text_msg, register_username),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send your username as text (or tap Skip Username ➡️ / send /skip), or /cancel.",
                            REGISTER_USERNAME,
                            reply_markup=InlineKeyboardMarkup(
                                [
                                    [
                                        InlineKeyboardButton(
                                            "Skip Username ➡️",
                                            callback_data="reg:skip_username",
                                        )
                                    ],
                                    _nav_row(back_cb="reg:back", cancel_cb="reg:cancel"),
                                ]
                            ),
                        ),
                    ),
                ],
                REGISTER_EMAIL: [
                    CallbackQueryHandler(register_back_to_username, pattern=r"^reg:back$"),
                    CallbackQueryHandler(register_cancel_callback, pattern=r"^reg:cancel$"),
                    MessageHandler(text_msg, register_email),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send your @polytechnique.edu email address as text, or /cancel.",
                            REGISTER_EMAIL,
                            reply_markup=_nav_markup(
                                back_cb="reg:back", cancel_cb="reg:cancel"
                            ),
                        ),
                    ),
                ],
                REGISTER_CONFIRM: [
                    CallbackQueryHandler(
                        register_confirm_callback,
                        pattern=r"^reg:(confirm|set_level|set_arkose|back|cancel)$",
                    ),
                    MessageHandler(text_msg, register_confirm_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please tap Confirm & Register ✅, Back ⬅️, or Cancel ❌ above (or /cancel).",
                            REGISTER_CONFIRM,
                            reply_markup=_nav_markup(
                                back_cb="reg:back", cancel_cb="reg:cancel"
                            ),
                        ),
                    ),
                ],
                REGISTER_LEVEL: [
                    CallbackQueryHandler(
                        register_level_callback,
                        pattern=r"^reg:(level_preset:[0-9]+|clear_level|back|cancel)$",
                    ),
                    MessageHandler(text_msg, register_level_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please select a level preset button or type your climbing level as text, or /cancel.",
                            REGISTER_LEVEL,
                            reply_markup=_nav_markup(
                                back_cb="reg:back", cancel_cb="reg:cancel"
                            ),
                        ),
                    ),
                ],
                REGISTER_ARKOSE: [
                    CallbackQueryHandler(
                        register_arkose_callback,
                        pattern=r"^reg:(clear_arkose|back|cancel)$",
                    ),
                    MessageHandler(text_msg, register_arkose_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send your Arkose profile link as text, or tap Back / Cancel above (or /cancel).",
                            REGISTER_ARKOSE,
                            reply_markup=_nav_markup(
                                back_cb="reg:back", cancel_cb="reg:cancel"
                            ),
                        ),
                    ),
                ],
                EDITPROFILE_MENU: [
                    CallbackQueryHandler(editprofile_menu_callback, pattern=r"^editprof:"),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        _non_text_prompt(
                            "Please tap one of the profile buttons above, or /cancel.",
                            EDITPROFILE_MENU,
                            reply_markup=_nav_markup(cancel_cb="editprof:cancel"),
                        ),
                    ),
                ],
                EDITPROFILE_NAME: [
                    CallbackQueryHandler(
                        editprofile_menu_callback, pattern=r"^editprof:(back|cancel)$"
                    ),
                    MessageHandler(text_msg, editprofile_name_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the new full name as text, or /cancel.",
                            EDITPROFILE_NAME,
                            reply_markup=_nav_markup(
                                back_cb="editprof:back", cancel_cb="editprof:cancel"
                            ),
                        ),
                    ),
                ],
                EDITPROFILE_USERNAME: [
                    CallbackQueryHandler(
                        editprofile_menu_callback,
                        pattern=r"^editprof:(clear_username|back|cancel)$",
                    ),
                    MessageHandler(text_msg, editprofile_username_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the new username as text (or tap Clear Username 🗑️), or /cancel.",
                            EDITPROFILE_USERNAME,
                            reply_markup=InlineKeyboardMarkup(
                                [
                                    [
                                        InlineKeyboardButton(
                                            "Clear Username 🗑️",
                                            callback_data="editprof:clear_username",
                                        )
                                    ],
                                    _nav_row(
                                        back_cb="editprof:back",
                                        cancel_cb="editprof:cancel",
                                    ),
                                ]
                            ),
                        ),
                    ),
                ],
                EDITPROFILE_EMAIL: [
                    CallbackQueryHandler(
                        editprofile_menu_callback, pattern=r"^editprof:(back|cancel)$"
                    ),
                    MessageHandler(text_msg, editprofile_email_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the new @polytechnique.edu email address as text, or /cancel.",
                            EDITPROFILE_EMAIL,
                            reply_markup=_nav_markup(
                                back_cb="editprof:back", cancel_cb="editprof:cancel"
                            ),
                        ),
                    ),
                ],
                EDITPROFILE_LEVEL: [
                    CallbackQueryHandler(
                        editprofile_menu_callback,
                        pattern=r"^editprof:(level_preset:[0-9]+|clear_level|back|cancel)$",
                    ),
                    MessageHandler(text_msg, editprofile_level_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please select a climbing level button or send your level as text, or /cancel.",
                            EDITPROFILE_LEVEL,
                            reply_markup=_nav_markup(
                                back_cb="editprof:back", cancel_cb="editprof:cancel"
                            ),
                        ),
                    ),
                ],
                EDITPROFILE_ARKOSE: [
                    CallbackQueryHandler(
                        editprofile_menu_callback,
                        pattern=r"^editprof:(clear_arkose|back|cancel)$",
                    ),
                    MessageHandler(text_msg, editprofile_arkose_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send your Arkose app profile link as text, or /cancel.",
                            EDITPROFILE_ARKOSE,
                            reply_markup=_nav_markup(
                                back_cb="editprof:back", cancel_cb="editprof:cancel"
                            ),
                        ),
                    ),
                ],
                EDITPROFILE_PRIVACY: [
                    CallbackQueryHandler(
                        editprofile_menu_callback,
                        pattern=r"^editprof:(priv:(full_name|email|level|arkose|history)|back|cancel)$",
                    ),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        _non_text_prompt(
                            "Please tap one of the privacy toggle buttons above, or Back / Cancel.",
                            EDITPROFILE_PRIVACY,
                            reply_markup=_nav_markup(
                                back_cb="editprof:back", cancel_cb="editprof:cancel"
                            ),
                        ),
                    ),
                ],
                EDITPROFILE_CONFIRM: [
                    CallbackQueryHandler(
                        editprofile_confirm_callback,
                        pattern=r"^editprof:(confirm|back|cancel)$",
                    ),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        _non_text_prompt(
                            "Please tap Confirm Changes ✅, Back ⬅️, or Cancel ❌ above (or /cancel).",
                            EDITPROFILE_CONFIRM,
                            reply_markup=_nav_markup(
                                back_cb="editprof:back", cancel_cb="editprof:cancel"
                            ),
                        ),
                    ),
                ],
                SUBMIT_ROUTE: [
                    CallbackQueryHandler(
                        submit_route_select_callback,
                        pattern=r"^subroute:(pick:[0-9]+|cancel)$",
                    ),
                    MessageHandler(text_msg, submit_select_route),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please tap a route button above or reply with a valid numeric route ID (e.g. 1), or /cancel.",
                            SUBMIT_ROUTE,
                            reply_markup=_nav_markup(cancel_cb="subroute:cancel"),
                        ),
                    ),
                ],
                SUBMIT_PROOF: [
                    CallbackQueryHandler(
                        submit_proof_nav_callback,
                        pattern=r"^subroute:(back|cancel)$",
                    ),
                    MessageHandler(MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND, receive_proof),
                ],
                ADDROUTE_CATEGORY: [
                    CallbackQueryHandler(
                        addroute_category_callback, pattern=r"^addroute:(cat:[0-9]+|cancel)$"
                    ),
                    MessageHandler(text_msg, addroute_category_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            f"Please choose a category ({', '.join(ROUTE_CATEGORIES)}), or /cancel.",
                            ADDROUTE_CATEGORY,
                            reply_markup=_nav_markup(cancel_cb="addroute:cancel"),
                        ),
                    ),
                ],
                ADDROUTE_NAME: [
                    CallbackQueryHandler(
                        addroute_name_callback, pattern=r"^addroute:(back|cancel)$"
                    ),
                    MessageHandler(text_msg, addroute_name),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the route name as text, or /cancel.",
                            ADDROUTE_NAME,
                            reply_markup=_nav_markup(
                                back_cb="addroute:back", cancel_cb="addroute:cancel"
                            ),
                        ),
                    ),
                ],
                ADDROUTE_POINTS: [
                    CallbackQueryHandler(
                        addroute_points_callback, pattern=r"^addroute:(back|cancel)$"
                    ),
                    MessageHandler(text_msg, addroute_points),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please enter the points as a positive number, or /cancel.",
                            ADDROUTE_POINTS,
                            reply_markup=_nav_markup(
                                back_cb="addroute:back", cancel_cb="addroute:cancel"
                            ),
                        ),
                    ),
                ],
                ADDROUTE_DURATION: [
                    CallbackQueryHandler(
                        addroute_duration_callback,
                        pattern=r"^addroute:(dur:(default|permanent)|back|cancel)$",
                    ),
                    CommandHandler("skip", addroute_duration_skip, filters=MSG_COMMAND_FILTER),
                    MessageHandler(text_msg, addroute_duration_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            f"Please enter a number of days (1 to {MAX_ROUTE_ACTIVE_DAYS}), "
                            f"'default' ({DEFAULT_ROUTE_ACTIVE_DAYS} days), 'permanent', or tap a button above (or /cancel).",
                            ADDROUTE_DURATION,
                            reply_markup=_nav_markup(
                                back_cb="addroute:back", cancel_cb="addroute:cancel"
                            ),
                        ),
                    ),
                ],
                ADDROUTE_ZONE: [
                    CallbackQueryHandler(
                        addroute_zone_callback, pattern=r"^addroute:(skipzone|back|cancel)$"
                    ),
                    CommandHandler("skip", addroute_zone_skip, filters=MSG_COMMAND_FILTER),
                    MessageHandler(text_msg, addroute_zone_text),
                    MessageHandler(non_text_msg, addroute_zone_non_text),
                ],
                ADDROUTE_PHOTOS: [
                    CallbackQueryHandler(
                        addroute_photos_callback,
                        pattern=r"^addroute:(done|cancel|setzone|back)$",
                    ),
                    CommandHandler(
                        ["done", "skip"], addroute_photos_done, filters=MSG_COMMAND_FILTER
                    ),
                    MessageHandler(image_filter & ~filters.COMMAND, addroute_receive_photo),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        addroute_photos_non_image,
                    ),
                ],
                EDITROUTE_SELECT: [
                    CallbackQueryHandler(
                        editroute_select_callback, pattern=r"^editroute:(pick:[0-9]+|cancel)$"
                    ),
                    MessageHandler(text_msg, editroute_select_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please select a route button above or reply with a route ID, or /cancel.",
                            EDITROUTE_SELECT,
                            reply_markup=_nav_markup(cancel_cb="editroute:cancel"),
                        ),
                    ),
                ],
                EDITROUTE_MENU: [
                    CallbackQueryHandler(editroute_menu_callback, pattern=r"^editroute:"),
                    CommandHandler("done", editroute_done_cmd, filters=MSG_COMMAND_FILTER),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        _non_text_prompt(
                            "Please tap one of the edit buttons above (or send /done or /cancel).",
                            EDITROUTE_MENU,
                            reply_markup=_nav_markup(cancel_cb="editroute:cancel"),
                        ),
                    ),
                ],
                EDITROUTE_NAME: [
                    CallbackQueryHandler(
                        editroute_substate_nav_callback, pattern=r"^editroute:(back|cancel)$"
                    ),
                    MessageHandler(text_msg, editroute_name_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the new route name as text, or /cancel.",
                            EDITROUTE_NAME,
                            reply_markup=_nav_markup(
                                back_cb="editroute:back", cancel_cb="editroute:cancel"
                            ),
                        ),
                    ),
                ],
                EDITROUTE_CATEGORY: [
                    CallbackQueryHandler(
                        editroute_category_callback,
                        pattern=r"^editroute:(cat:[0-9]+|back|cancel)$",
                    ),
                    MessageHandler(text_msg, editroute_category_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            f"Please choose a category ({', '.join(ROUTE_CATEGORIES)}), or /cancel.",
                            EDITROUTE_CATEGORY,
                            reply_markup=_nav_markup(
                                back_cb="editroute:back", cancel_cb="editroute:cancel"
                            ),
                        ),
                    ),
                ],
                EDITROUTE_POINTS: [
                    CallbackQueryHandler(
                        editroute_substate_nav_callback, pattern=r"^editroute:(back|cancel)$"
                    ),
                    MessageHandler(text_msg, editroute_points_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please enter the points as a positive number, or /cancel.",
                            EDITROUTE_POINTS,
                            reply_markup=_nav_markup(
                                back_cb="editroute:back", cancel_cb="editroute:cancel"
                            ),
                        ),
                    ),
                ],
                EDITROUTE_DURATION: [
                    CallbackQueryHandler(
                        editroute_duration_callback,
                        pattern=r"^editroute:(dur:(default|permanent)|back|cancel)$",
                    ),
                    MessageHandler(text_msg, editroute_duration_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            f"Please enter a number of days (1 to {MAX_ROUTE_ACTIVE_DAYS}), "
                            f"'default' ({DEFAULT_ROUTE_ACTIVE_DAYS} days), or 'permanent', or /cancel.",
                            EDITROUTE_DURATION,
                            reply_markup=_nav_markup(
                                back_cb="editroute:back", cancel_cb="editroute:cancel"
                            ),
                        ),
                    ),
                ],
                EDITROUTE_ZONE: [
                    CallbackQueryHandler(
                        editroute_zone_callback,
                        pattern=r"^editroute:(clearzone|back|cancel)$",
                    ),
                    MessageHandler(text_msg, editroute_zone_text),
                    MessageHandler(non_text_msg, editroute_zone_non_text),
                ],
                EDITROUTE_PHOTOS: [
                    CallbackQueryHandler(
                        editroute_photos_callback,
                        pattern=r"^editroute:(photos_done|back|cancel)$",
                    ),
                    CommandHandler(
                        ["done", "skip"], editroute_photos_done, filters=MSG_COMMAND_FILTER
                    ),
                    MessageHandler(image_filter & ~filters.COMMAND, editroute_receive_photo),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        _non_text_prompt(
                            "Please send a picture (photo), or send /done when finished, or /cancel.",
                            EDITROUTE_PHOTOS,
                            reply_markup=_nav_markup(
                                back_cb="editroute:back", cancel_cb="editroute:cancel"
                            ),
                        ),
                    ),
                ],
                EDITROUTE_DELETE_CONFIRM: [
                    CallbackQueryHandler(
                        editroute_delete_confirm_callback,
                        pattern=r"^editroute:(delete_confirm|delete_back|cancel)$",
                    ),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        _non_text_prompt(
                            "Please tap Confirm Delete 🗑️, Back ⬅️, or Cancel ❌ above, or /cancel.",
                            EDITROUTE_DELETE_CONFIRM,
                            reply_markup=_nav_markup(
                                back_cb="editroute:delete_back",
                                cancel_cb="editroute:cancel",
                            ),
                        ),
                    ),
                ],
                REVIEW_REJECT_REASON: [
                    CallbackQueryHandler(
                        review_cancel_reason_callback,
                        pattern=r"^review:cancel_reason$",
                    ),
                    MessageHandler(text_msg, review_reject_reason_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the rejection reason as text, or /cancel.",
                            REVIEW_REJECT_REASON,
                            reply_markup=_nav_markup(cancel_cb="review:cancel_reason"),
                        ),
                    ),
                ],
                GUI_PROMPT_INPUT: [
                    CallbackQueryHandler(
                        gui_cancel_prompt_callback,
                        pattern=r"^gui:cancel_prompt$",
                    ),
                    MessageHandler(text_msg, gui_prompt_input_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send your reply as text, or /cancel.",
                            GUI_PROMPT_INPUT,
                            reply_markup=_nav_markup(cancel_cb="gui:cancel_prompt"),
                        ),
                    ),
                ],
                SUBMIT_CHALLENGE: [
                    CallbackQueryHandler(
                        submit_challenge_select_callback,
                        pattern=r"^subchal:(pick:[0-9]+|cancel)$",
                    ),
                    MessageHandler(text_msg, submit_challenge_select_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please tap a challenge button above or reply with a valid numeric challenge ID, or /cancel.",
                            SUBMIT_CHALLENGE,
                            reply_markup=_nav_markup(cancel_cb="subchal:cancel"),
                        ),
                    ),
                ],
                SUBMIT_CHALLENGE_PROOF: [
                    CallbackQueryHandler(
                        submit_challenge_noproof_callback,
                        pattern=r"^subchal:(noproof|back|cancel)$",
                    ),
                    CommandHandler(
                        "skip", submit_challenge_noproof_cmd, filters=MSG_COMMAND_FILTER
                    ),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        receive_challenge_proof,
                    ),
                ],
                ADDCHALLENGE_NAME: [
                    CallbackQueryHandler(
                        addchallenge_name_callback, pattern=r"^addchal:cancel$"
                    ),
                    MessageHandler(text_msg, addchallenge_name),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the challenge name as text, or /cancel.",
                            ADDCHALLENGE_NAME,
                            reply_markup=_nav_markup(cancel_cb="addchal:cancel"),
                        ),
                    ),
                ],
                ADDCHALLENGE_DESCRIPTION: [
                    CallbackQueryHandler(
                        addchallenge_description_skip,
                        pattern=r"^addchal:(skipdesc|back|cancel)$",
                    ),
                    CommandHandler(
                        "skip", addchallenge_description_skip, filters=MSG_COMMAND_FILTER
                    ),
                    MessageHandler(text_msg, addchallenge_description_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the challenge description as text (or tap Skip Description ➡️ / /skip), or /cancel.",
                            ADDCHALLENGE_DESCRIPTION,
                            reply_markup=_nav_markup(
                                back_cb="addchal:back", cancel_cb="addchal:cancel"
                            ),
                        ),
                    ),
                ],
                ADDCHALLENGE_POINTS: [
                    CallbackQueryHandler(
                        addchallenge_points_callback,
                        pattern=r"^addchal:(back|cancel)$",
                    ),
                    MessageHandler(text_msg, addchallenge_points),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please enter the points as a positive number, or /cancel.",
                            ADDCHALLENGE_POINTS,
                            reply_markup=_nav_markup(
                                back_cb="addchal:back", cancel_cb="addchal:cancel"
                            ),
                        ),
                    ),
                ],
                ADDCHALLENGE_PHOTOS: [
                    CallbackQueryHandler(
                        addchallenge_photos_callback,
                        pattern=r"^addchal:(done|back|cancel)$",
                    ),
                    CommandHandler(
                        ["done", "skip"],
                        addchallenge_photos_done,
                        filters=MSG_COMMAND_FILTER,
                    ),
                    MessageHandler(
                        image_filter & ~filters.COMMAND, addchallenge_receive_photo
                    ),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        addchallenge_photos_non_image,
                    ),
                ],
                EDITCHALLENGE_SELECT: [
                    CallbackQueryHandler(
                        editchallenge_select_callback,
                        pattern=r"^editchal:(pick:[0-9]+|cancel)$",
                    ),
                    MessageHandler(text_msg, editchallenge_select_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please select a challenge button above or reply with a challenge ID, or /cancel.",
                            EDITCHALLENGE_SELECT,
                            reply_markup=_nav_markup(cancel_cb="editchal:cancel"),
                        ),
                    ),
                ],
                EDITCHALLENGE_MENU: [
                    CallbackQueryHandler(editchallenge_menu_callback, pattern=r"^editchal:"),
                    CommandHandler("done", editchallenge_done_cmd, filters=MSG_COMMAND_FILTER),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        _non_text_prompt(
                            "Please tap one of the edit buttons above (or send /done or /cancel).",
                            EDITCHALLENGE_MENU,
                            reply_markup=_nav_markup(cancel_cb="editchal:cancel"),
                        ),
                    ),
                ],
                EDITCHALLENGE_NAME: [
                    CallbackQueryHandler(
                        editchallenge_substate_nav_callback,
                        pattern=r"^editchal:(back|cancel)$",
                    ),
                    MessageHandler(text_msg, editchallenge_name_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the new challenge name as text, or /cancel.",
                            EDITCHALLENGE_NAME,
                            reply_markup=_nav_markup(
                                back_cb="editchal:back", cancel_cb="editchal:cancel"
                            ),
                        ),
                    ),
                ],
                EDITCHALLENGE_DESCRIPTION: [
                    CallbackQueryHandler(
                        editchallenge_description_callback,
                        pattern=r"^editchal:(cleardesc|back|cancel)$",
                    ),
                    MessageHandler(text_msg, editchallenge_description_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the new challenge description as text (or 'none' to clear), or /cancel.",
                            EDITCHALLENGE_DESCRIPTION,
                            reply_markup=_nav_markup(
                                back_cb="editchal:back", cancel_cb="editchal:cancel"
                            ),
                        ),
                    ),
                ],
                EDITCHALLENGE_POINTS: [
                    CallbackQueryHandler(
                        editchallenge_substate_nav_callback,
                        pattern=r"^editchal:(back|cancel)$",
                    ),
                    MessageHandler(text_msg, editchallenge_points_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please enter the points as a positive number, or /cancel.",
                            EDITCHALLENGE_POINTS,
                            reply_markup=_nav_markup(
                                back_cb="editchal:back", cancel_cb="editchal:cancel"
                            ),
                        ),
                    ),
                ],
                EDITCHALLENGE_PHOTOS: [
                    CallbackQueryHandler(
                        editchallenge_photos_callback,
                        pattern=r"^editchal:(photos_done|back|cancel)$",
                    ),
                    CommandHandler(
                        ["done", "skip"],
                        editchallenge_photos_done,
                        filters=MSG_COMMAND_FILTER,
                    ),
                    MessageHandler(
                        image_filter & ~filters.COMMAND, editchallenge_receive_photo
                    ),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        _non_text_prompt(
                            "Please send a picture (photo), or send /done when finished, or /cancel.",
                            EDITCHALLENGE_PHOTOS,
                            reply_markup=_nav_markup(
                                back_cb="editchal:back", cancel_cb="editchal:cancel"
                            ),
                        ),
                    ),
                ],
                EDITCHALLENGE_DELETE_CONFIRM: [
                    CallbackQueryHandler(
                        editchallenge_delete_confirm_callback,
                        pattern=r"^editchal:(delete_confirm|delete_back|cancel)$",
                    ),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        _non_text_prompt(
                            "Please tap Confirm Delete 🗑️, Back ⬅️, or Cancel ❌ above, or /cancel.",
                            EDITCHALLENGE_DELETE_CONFIRM,
                            reply_markup=_nav_markup(
                                back_cb="editchal:delete_back",
                                cancel_cb="editchal:cancel",
                            ),
                        ),
                    ),
                ],
                CHALLENGE_REVIEW_REJECT_REASON: [
                    CallbackQueryHandler(
                        challenge_review_cancel_reason_callback,
                        pattern=r"^creview:cancel_reason$",
                    ),
                    MessageHandler(text_msg, challenge_review_reject_reason_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the rejection reason as text, or /cancel.",
                            CHALLENGE_REVIEW_REJECT_REASON,
                            reply_markup=_nav_markup(cancel_cb="creview:cancel_reason"),
                        ),
                    ),
                ],
                ADDROUTESETTER_INPUT: [
                    CallbackQueryHandler(
                        addroutesetter_pick_callback,
                        pattern=r"^rs:(add:[0-9]+|back|cancel)$",
                    ),
                    MessageHandler(text_msg, addroutesetter_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please select a climber above or send a numeric Telegram ID, or /cancel.",
                            ADDROUTESETTER_INPUT,
                            reply_markup=_nav_markup(
                                back_cb="rs:back", cancel_cb="rs:cancel"
                            ),
                        ),
                    ),
                ],
                CREATEDUO_NAME: [
                    CallbackQueryHandler(
                        createduo_cancel_callback, pattern=r"^createduo:cancel$"
                    ),
                    MessageHandler(text_msg, createduo_name_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send your duo name as text, or /cancel.",
                            CREATEDUO_NAME,
                            reply_markup=_nav_markup(cancel_cb="createduo:cancel"),
                        ),
                    ),
                ],
                LEAVEDUO_CONFIRM: [
                    CallbackQueryHandler(
                        leaveduo_confirm_callback,
                        pattern=r"^leaveduo:(confirm|cancel)$",
                    ),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        _non_text_prompt(
                            "Please tap the Confirm Leave or Cancel button above, or /cancel.",
                            LEAVEDUO_CONFIRM,
                            reply_markup=_nav_markup(cancel_cb="leaveduo:cancel"),
                        ),
                    ),
                ],
                ADJUSTPOINTS_USER: [
                    CallbackQueryHandler(
                        adjustpoints_user_callback,
                        pattern=r"^adjpts:(pick:[0-9]+|cancel)$",
                    ),
                    MessageHandler(text_msg, adjustpoints_user_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please select a climber above or send their Telegram ID / @username as text, or /cancel.",
                            ADJUSTPOINTS_USER,
                            reply_markup=_nav_markup(cancel_cb="adjpts:cancel"),
                        ),
                    ),
                ],
                ADJUSTPOINTS_DELTA: [
                    CallbackQueryHandler(
                        adjustpoints_delta_callback,
                        pattern=r"^adjpts:(back|cancel)$",
                    ),
                    MessageHandler(text_msg, adjustpoints_delta_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please enter a non-zero integer to add or subtract (e.g. +15 or -10), or /cancel.",
                            ADJUSTPOINTS_DELTA,
                            reply_markup=_nav_markup(
                                back_cb="adjpts:back", cancel_cb="adjpts:cancel"
                            ),
                        ),
                    ),
                ],
                ADJUSTPOINTS_REASON: [
                    CallbackQueryHandler(
                        adjustpoints_reason_callback,
                        pattern=r"^adjpts:(skip_reason|back|cancel)$",
                    ),
                    CommandHandler(
                        "skip", adjustpoints_reason_text, filters=MSG_COMMAND_FILTER
                    ),
                    MessageHandler(text_msg, adjustpoints_reason_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the reason as text (or tap Skip Reason ➡️ / /skip), or /cancel.",
                            ADJUSTPOINTS_REASON,
                            reply_markup=_nav_markup(
                                back_cb="adjpts:back", cancel_cb="adjpts:cancel"
                            ),
                        ),
                    ),
                ],
                SUBMIT_HOLIDAY_PROOF: [
                    CallbackQueryHandler(
                        submit_holiday_cancel_callback,
                        pattern=r"^subholiday:cancel$",
                    ),
                    MessageHandler(
                        MSG_COMMAND_FILTER & filters.ALL & ~filters.COMMAND,
                        receive_holiday_proof,
                    ),
                ],
                HOLIDAY_REVIEW_REJECT_REASON: [
                    CallbackQueryHandler(
                        holiday_review_cancel_reason_callback,
                        pattern=r"^hreview:cancel_reason$",
                    ),
                    MessageHandler(text_msg, holiday_review_reject_reason_text),
                    MessageHandler(
                        non_text_msg,
                        _non_text_prompt(
                            "Please send the rejection reason as text, or /cancel.",
                            HOLIDAY_REVIEW_REJECT_REASON,
                            reply_markup=_nav_markup(cancel_cb="hreview:cancel_reason"),
                        ),
                    ),
                ],
            },
            fallbacks=[CommandHandler("cancel", cancel, filters=MSG_COMMAND_FILTER)],
            allow_reentry=True,
        )

    application = (
        ApplicationBuilder()
        .token(token)
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    application.bot_data["store"] = store
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r"No `JobQueue` set up",
            category=PTBUserWarning,
        )
        job_queue = application.job_queue
    if job_queue is not None:
        async def _expire_routes_job(ctx: ContextTypes.DEFAULT_TYPE) -> None:
            try:
                count = _store(ctx).deactivate_expired_routes()
                if count:
                    LOGGER.info("Auto-deactivated %d expired route(s)", count)
            except Exception:
                LOGGER.exception("Error in periodic route expiration job")

        job_queue.run_repeating(_expire_routes_job, interval=3600, first=60)
    application.add_handlers(
        [
            conversation,
            CommandHandler("cancel", cancel_idle, filters=MSG_COMMAND_FILTER),
            CommandHandler("start", start, filters=MSG_COMMAND_FILTER),
            CommandHandler("menu", menu_command, filters=MSG_COMMAND_FILTER),
            CommandHandler(
                ["rules", "help", "points"], rules_command, filters=MSG_COMMAND_FILTER
            ),
            CommandHandler("commands", commands_command, filters=MSG_COMMAND_FILTER),
            CommandHandler(["role", "admin"], role_status, filters=MSG_COMMAND_FILTER),
            CommandHandler("routes", routes, filters=MSG_COMMAND_FILTER),
            CommandHandler(["route", "routeinfo"], route_info, filters=MSG_COMMAND_FILTER),
            CommandHandler("challenges", challenges_cmd, filters=MSG_COMMAND_FILTER),
            CommandHandler(
                ["challenge", "challengeinfo"], challenge_info_cmd, filters=MSG_COMMAND_FILTER
            ),
            CommandHandler("duos", duos_cmd, filters=MSG_COMMAND_FILTER),
            CommandHandler(["duo", "duoinfo"], duo_info_cmd, filters=MSG_COMMAND_FILTER),
            CommandHandler("joinduo", join_duo_cmd, filters=MSG_COMMAND_FILTER),
            CommandHandler("withdraw", withdraw, filters=MSG_COMMAND_FILTER),
            CommandHandler(
                "withdrawchallenge", withdraw_challenge_cmd, filters=MSG_COMMAND_FILTER
            ),
            CommandHandler(
                "withdrawholiday", withdraw_holiday_cmd, filters=MSG_COMMAND_FILTER
            ),
            CommandHandler(["profile", "me"], profile, filters=MSG_COMMAND_FILTER),
            CommandHandler("profiles", profiles_cmd, filters=MSG_COMMAND_FILTER),
            CommandHandler("pending", pending, filters=MSG_COMMAND_FILTER),
            CommandHandler(
                ["submissions", "allsubmissions"],
                all_submissions_cmd,
                filters=MSG_COMMAND_FILTER,
            ),
            CommandHandler(["submission", "view"], view_submission, filters=MSG_COMMAND_FILTER),
            CommandHandler(["approve", "reject"], review, filters=MSG_COMMAND_FILTER),
            CommandHandler(["zone", "partial"], zone_review_cmd, filters=MSG_COMMAND_FILTER),
            CommandHandler("reopen", reopen_submission_cmd, filters=MSG_COMMAND_FILTER),
            CommandHandler(
                ["challengesubmissions", "allchallengesubmissions"],
                all_challenge_submissions_cmd,
                filters=MSG_COMMAND_FILTER,
            ),
            CommandHandler(
                ["challengesubmission", "viewchallenge"],
                view_challenge_submission_cmd,
                filters=MSG_COMMAND_FILTER,
            ),
            CommandHandler(
                ["approvechallenge", "rejectchallenge"],
                review_challenge_cmd,
                filters=MSG_COMMAND_FILTER,
            ),
            CommandHandler(
                "reopenchallenge",
                reopen_challenge_submission_cmd,
                filters=MSG_COMMAND_FILTER,
            ),
            CommandHandler(
                ["approveholiday", "rejectholiday"],
                review_holiday_cmd,
                filters=MSG_COMMAND_FILTER,
            ),
            CommandHandler("holidaymode", holidaymode_cmd, filters=MSG_COMMAND_FILTER),
            CommandHandler(
                ["routesetters", "setters"], routesetters_cmd, filters=MSG_COMMAND_FILTER
            ),
            CommandHandler(
                ["addroutesetter", "setroutesetter"],
                addroutesetter_cmd,
                filters=MSG_COMMAND_FILTER,
            ),
            CommandHandler(
                ["removeroutesetter", "delroutesetter"],
                removeroutesetter_cmd,
                filters=MSG_COMMAND_FILTER,
            ),
            CommandHandler(["logs", "auditlogs"], logs_cmd, filters=MSG_COMMAND_FILTER),
            CommandHandler(
                ["profilerequests", "regrequests"],
                regrequests_cmd,
                filters=MSG_COMMAND_FILTER,
            ),
            CommandHandler(
                ["approvereq", "rejectreq", "approvereg", "rejectreg"],
                review_reg_request_cmd,
                filters=MSG_COMMAND_FILTER,
            ),
            CommandHandler("export", export_results, filters=MSG_COMMAND_FILTER),
            CommandHandler("leaderboard", leaderboard, filters=MSG_COMMAND_FILTER),
            CommandHandler(["broadcast", "announce"], broadcast, filters=MSG_COMMAND_FILTER),
            CallbackQueryHandler(
                review_callback,
                pattern=r"^review:(approve|reject|reject_now|zone|zone_preset|back):[0-9]+$",
            ),
            CallbackQueryHandler(
                challenge_review_callback,
                pattern=r"^creview:(approve|reject|reject_now|back):[0-9]+$",
            ),
            CallbackQueryHandler(
                holiday_review_callback,
                pattern=r"^hreview:(approve|reject|reject_now|back):[0-9]+$",
            ),
            CallbackQueryHandler(
                pending_callback,
                pattern=r"^pending:(page:[0-9]+|review:(route:|challenge:|holiday:)?[0-9]+|next(:(route:|challenge:|holiday:)?[0-9]+)?)$",
            ),
            CallbackQueryHandler(
                regreq_callback, pattern=r"^regreq:(approve|reject):[0-9]+$"
            ),
            CallbackQueryHandler(route_view_callback, pattern=r"^route:view:[0-9]+$"),
            CallbackQueryHandler(
                challenge_view_callback, pattern=r"^challenge:view:[0-9]+$"
            ),
            CallbackQueryHandler(
                duo_view_callback, pattern=r"^duo:(view|join):[0-9]+$"
            ),
            CallbackQueryHandler(
                duoreq_callback, pattern=r"^duoreq:(approve|reject):[0-9]+$"
            ),
            CallbackQueryHandler(
                profile_view_callback, pattern=r"^profile:view:[0-9]+$"
            ),
            CallbackQueryHandler(
                holiday_mode_callback, pattern=r"^holiday:toggle:(on|off)$"
            ),
            CallbackQueryHandler(routesetter_callback, pattern=r"^rs:remove:[0-9]+$"),
            CallbackQueryHandler(
                logs_callback,
                pattern=r"^logs:(filter:(all|climber|routesetter|admin):[0-9]+|export:(all|climber|routesetter|admin))$",
            ),
            CallbackQueryHandler(gui_callback, pattern=r"^gui:(?!cancel_prompt$)"),
            CallbackQueryHandler(
                stale_addroute_callback,
                pattern=r"^(addroute|editroute|addchal|editchal|subchal|subroute|subholiday|createduo|leaveduo|adjpts|reg|editprof|rs):|^(review|creview|hreview):cancel_reason$|^gui:cancel_prompt$",
            ),
        ]
    )
    application.add_error_handler(_error_handler)
    return application


def _load_env_file(path: str = ".env") -> None:
    """Loads key-value pairs from .env if present and not already set in os.environ."""
    env_path = Path(path)
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    _load_env_file()
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN must be set")
    if not _admin_ids():
        LOGGER.warning("ADMIN_IDS is empty or invalid; no admin commands will be authorized.")
    application = build_application(token, os.getenv("DATABASE_PATH", "climbx_league.sqlite3"))
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    application.run_polling()


if __name__ == "__main__":
    main()
