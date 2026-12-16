from rasmai.web.dashboard.analysis import (  # noqa: F401
    StillBuilding,
    warm_recent,
)
from rasmai.web.dashboard.overview import (  # noqa: F401
    holiday_payload,
    notice_payload,
    servers_payload,
    servers_down_note,
)
from rasmai.web.dashboard.areas import area_image  # noqa: F401
from rasmai.web.dashboard.refresh import refresh_jobs  # noqa: F401
from rasmai.web.dashboard.files import game_icon, jacket, nameplate  # noqa: F401
from rasmai.web.dashboard.public_profile import public_payload  # noqa: F401
from rasmai.web.dashboard.auth import handle_auth  # noqa: F401
from rasmai.web.dashboard.routes import (  # noqa: F401
    handle_get,
    handle_post,
    kamaitachi_callback,
)
