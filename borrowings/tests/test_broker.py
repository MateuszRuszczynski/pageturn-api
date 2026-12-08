from importlib import import_module

from django.test import SimpleTestCase


class RedisBrokerTests(SimpleTestCase):
    def test_redis_transport_can_be_imported(self):
        import_module("kombu.transport.redis")
