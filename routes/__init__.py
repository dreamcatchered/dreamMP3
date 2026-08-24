"""Flask blueprints. Importing this package registers all HTTP endpoints."""
from flask import Blueprint

pages_bp = Blueprint('pages', __name__)
files_bp = Blueprint('files', __name__)
uploads_bp = Blueprint('uploads', __name__)
public_api_bp = Blueprint('public_api', __name__)

from . import pages  # noqa: E402,F401
from . import files  # noqa: E402,F401
from . import uploads  # noqa: E402,F401
from . import public_api  # noqa: E402,F401