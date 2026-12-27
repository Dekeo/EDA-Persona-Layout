"""Cancellation handles for tabs that have not yet received a server plan ID."""

from collections import OrderedDict
from re import fullmatch
from threading import Lock

from ..boardfit.store import StalePlan


class PreviewRequests:
    """A request ID can only revoke one preview. It can never authorize a save."""

    def __init__(self, studio):
        self.studio = studio
        self.lock = Lock()
        self._entries = OrderedDict()

    @staticmethod
    def _key(owner, request_id):
        if not isinstance(request_id, str) or not fullmatch("[0-9a-f]{32}", request_id):
            raise ValueError("预览请求标识无效。")
        return owner, request_id

    def _remember(self, key, value):
        self._entries[key] = value
        self._entries.move_to_end(key)
        while len(self._entries) > 256:
            # Never forget the only cancellation handle for a live offer.
            _, evicted = self._entries.popitem(last=False)
            if isinstance(evicted, str):
                self.studio.discard(evicted)

    def _cancel(self, key):
        previous = self._entries.get(key)
        self._remember(key, None)
        if isinstance(previous, str):
            return self.studio.discard(previous), previous
        return previous is not None, None

    def reserve(self, owner, body):
        if "request_id" not in body:
            return None
        key = self._key(owner, body["request_id"])
        with self.lock:
            if key in self._entries:
                self._cancel(key)
                raise StalePlan("该预览请求已取消或使用，请重新预览。")
            ticket = object()
            self._remember(key, ticket)
        return key, ticket

    def bind(self, reservation, rid):
        if reservation is None:
            return
        key, ticket = reservation
        with self.lock:
            if self._entries.get(key) is ticket:
                self._remember(key, rid)
                return
        if rid:
            self.studio.discard(rid)
        raise StalePlan("页面已离开或预览请求已取消，未保留本次计划。")

    def cancel(self, owner, request_id):
        key = self._key(owner, request_id)
        with self.lock:
            # A navigation beacon can reach the server before the original POST.
            return self._cancel(key)
