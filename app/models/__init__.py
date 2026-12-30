"""SQLAlchemy models, one module per area (for example `photo.py`).

Import every model module here, so that `Base.metadata` knows all tables when
Alembic autogenerates a migration (see `migrations/env.py` and `app/db.py`).
"""

from app.models import activity as activity
from app.models import geocoding as geocoding
from app.models import job as job
from app.models import municipality as municipality
from app.models import photo as photo
from app.models import place as place
from app.models import security_event as security_event
from app.models import session as session
from app.models import user as user
