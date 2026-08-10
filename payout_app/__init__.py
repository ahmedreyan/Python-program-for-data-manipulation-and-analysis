"""Growth Initiative payout app — submissions in, payout report out.

Run it with:  flask --app payout_app run
"""

from .app import create_app

__all__ = ["create_app"]
