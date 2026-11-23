"""Build an isolated private ESP32 test package; never contacts hardware."""
import re


def configure_sketch(source, ssid, password):
    for value, minimum, maximum in ((ssid, 1, 32), (password, 8, 63)):
        if (not isinstance(value, str) or not minimum <= len(value.encode('utf-8')) <= maximum
                or any(ord(c) < 32 or ord(c) > 126 or c in '\\"' for c in value)):
            raise ValueError('Unsupported Wi-Fi setting')
    result = source
    for name, value in (('SMARTDOSE_WIFI_SSID', ssid), ('SMARTDOSE_WIFI_PASSWORD', password)):
        pattern = r'(?m)^(\s*#\s*define\s+' + name + r'\s+)"[^"\r\n]*"(\s*(?://[^\r\n]*)?)$'
        result, count = re.subn(pattern, lambda m: m.group(1) + '"' + value + '"' + m.group(2), result)
        if count != 1:
            raise ValueError('Unexpected Wi-Fi definition')
    result, count = re.subn(r'first = "STREAM V3" \+ attempt;',
                            'first = "ONLINE V1" + attempt;', result)
    if count != 1:
        raise ValueError('Unexpected diagnostic marker')
    return result
