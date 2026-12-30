"""In-memory profile registry, ready for future HA storage adapter."""
from .model import BillingProfile


class ProfileManager:
    def __init__(self):
        self._profiles = {}

    def add(self, profile: BillingProfile):
        if profile.profile_id in self._profiles:
            raise ValueError('Duplicate profile id')
        self._profiles[profile.profile_id] = profile

    def get(self, profile_id):
        return self._profiles[profile_id]

    def all(self):
        return tuple(self._profiles.values())
