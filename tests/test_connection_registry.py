from app.core.device_hub import get_device_hub


def test_device_hub_registry_direct_access():
    device_id = "test-device-999"
    fake = {"name": "test_esp32"}
    hub = get_device_hub()
    hub.register_esp32(device_id, fake)
    try:
        assert hub.get_esp32(device_id) is fake
        assert (device_id, fake) in list(hub.all_esp32().items())
    finally:
        hub.unregister_esp32(device_id)
    assert hub.get_esp32(device_id) is None
