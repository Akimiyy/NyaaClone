import os

from flask import Blueprint, render_template

bp = Blueprint("legal", __name__)

LAST_UPDATED = "[date of publication]"


@bp.app_context_processor
def site_details():
    return {
        "site_name": os.environ.get("SITE_NAME", "NyaaClone"),
        "contact_email": os.environ.get("CONTACT_EMAIL", "abuse@example.com"),
        "last_updated": LAST_UPDATED,
    }


@bp.get("/terms")
def terms():
    return render_template("terms.html")


@bp.get("/privacy")
def privacy():
    return render_template("privacy.html")


@bp.get("/takedown")
def takedown():
    return render_template("takedown.html")


@bp.get("/abuse")
def abuse():
    return render_template("abuse.html")