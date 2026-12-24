# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Connector callbacks and signed events, registered under the host security hooks."""

from flask import Blueprint, request


def create_blueprint(host):
    routes = Blueprint("personal_connectors", __name__)

    @routes.before_request
    def release_guard():
        from guduu_personal.catalog import launch_policy
        provider = request.path.split("/")[2]
        if not launch_policy.allowed("connectors", provider):
            raise host.Rejected(launch_policy.ERROR, 403)
        if "/events/" in request.path and not launch_policy.allowed("services", "google.events"):
            raise host.Rejected(launch_policy.ERROR, 403)

    @routes.post("/personal-ai/google/events/gmail")
    @routes.post("/personal-ai/google/events/calendar")
    def google_change_event():
        from guduu_personal.connectors import google_event_inbox

        source = "gmail" if request.path == google_event_inbox.GMAIL else "calendar"
        return google_event_inbox.receive(host, request, source)

    @routes.post("/personal-ai/slack/events")
    def slack_saved_event():
        from guduu_personal.goals import proactive_events

        return proactive_events.receive(host, request)

    @routes.route("/personal-ai/slack/callback", methods=["GET"])
    def slack_callback():
        from flask import redirect
        from guduu_personal.connectors import slack_connection

        if any(len(request.args.getlist(k)) != 1 for k in request.args):
            raise host.Rejected("INVALID_REQUEST")
        try:
            target = slack_connection.callback(request.args)
        except ValueError:
            raise host.Rejected("INVALID_REQUEST") from None
        response = redirect(target, 302)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @routes.route("/personal-ai/dropbox/callback", methods=["GET"])
    def dropbox_callback():
        from flask import redirect
        from guduu_personal.connectors import dropbox_connection

        if any(len(request.args.getlist(k)) != 1 for k in request.args):
            raise host.Rejected("INVALID_REQUEST")
        try:
            target = dropbox_connection.callback(request.args)
        except ValueError:
            raise host.Rejected("INVALID_REQUEST") from None
        response = redirect(target, 302)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @routes.route("/personal-ai/mcp/callback", methods=["GET"])
    def mcp_callback():
        from flask import redirect
        from guduu_personal.connectors import mcp_oauth

        if any(len(request.args.getlist(k)) != 1 for k in request.args):
            raise host.Rejected("INVALID_REQUEST")
        try:
            target = mcp_oauth.callback(request.args)
        except ValueError:
            raise host.Rejected("INVALID_REQUEST") from None
        response = redirect(target, 302)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @routes.route("/personal-ai/notion/callback", methods=["GET"])
    def notion_callback():
        from flask import redirect
        from guduu_personal.connectors import notion_connection

        if any(len(request.args.getlist(k)) != 1 for k in request.args):
            raise host.Rejected("INVALID_REQUEST")
        try:
            target = notion_connection.callback(request.args)
        except ValueError:
            raise host.Rejected("INVALID_REQUEST") from None
        response = redirect(target, 302)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @routes.route("/personal-ai/google/callback", methods=["GET"])
    def google_callback():
        from flask import redirect
        from guduu_personal.connectors import google_connection

        if any(len(request.args.getlist(k)) != 1 for k in request.args):
            raise host.Rejected("INVALID_REQUEST")
        try:
            target = google_connection.callback(request.args)
        except ValueError:
            raise host.Rejected("INVALID_REQUEST") from None
        response = redirect(target, 302)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @routes.route("/personal-ai/x/callback", methods=["GET"])
    def x_callback():
        from flask import redirect
        from guduu_personal.connectors import x_connection

        if any(len(request.args.getlist(k)) != 1 for k in request.args):
            raise host.Rejected("INVALID_REQUEST")
        try:
            target = x_connection.callback(request.args)
        except ValueError:
            raise host.Rejected("INVALID_REQUEST") from None
        response = redirect(target, 302)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    return routes
