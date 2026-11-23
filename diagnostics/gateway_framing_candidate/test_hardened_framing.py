"""Offline socket tests for isolated candidate; no live services or devices."""
import http.client
import socket
import unittest
import gateway_proxy as gateway


def read_wire(wire):
    sender, receiver = socket.socketpair()
    try:
        sender.sendall(wire)
        sender.shutdown(socket.SHUT_WR)
        response = http.client.HTTPResponse(receiver)
        response.begin()
        try:
            return gateway._read_limited(response, object())
        finally:
            response.close()
    finally:
        sender.close()
        receiver.close()


class Framing(unittest.TestCase):
    def test_complete_explicit_frames(self):
        for wire, expected in [
            (b'HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello', b'hello'),
            (b'HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n', b''),
            (b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n', b'hello'),
            (b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nhe\r\n3\r\nllo\r\n0\r\n\r\n', b'hello'),
            (b'HTTP/1.1 204 No Content\r\n\r\n', b'')]:
            with self.subTest(wire=wire): self.assertEqual(read_wire(wire), expected)

    def test_unframed_or_ambiguous_rejected(self):
        for wire in [
            b'HTTP/1.1 200 OK\r\n\r\n{}',
            b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n{}',
            b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n',
            b'HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip\r\n\r\n{}',
            b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n',
            b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1;foo=bar\r\nx\r\n0\r\n\r\n',
            b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0\r\nETag: test\r\n\r\n',
            b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n40001\r\n',
        ]:
            with self.subTest(wire=wire):
                with self.assertRaises(ValueError): read_wire(wire)

    def test_truncation_rejected(self):
        for wire in [
            b'HTTP/1.1 200 OK\r\nContent-Length: 8\r\n\r\nhello',
            b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n',
            b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n8\r\nhello',
            b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhelloXX0\r\n\r\n',
            b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n',
        ]:
            with self.subTest(wire=wire):
                with self.assertRaises((ValueError, http.client.IncompleteRead)): read_wire(wire)


if __name__ == '__main__': unittest.main()
