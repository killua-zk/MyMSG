
import os
import socket
import hashlib
import tempfile

from config import MESSAGE_PORT, MESSAGE_KEY
from crypto import encrypt, decrypt


FILE_PREFIX = b"\x00MYMSG/1 FILE\x00"

CHUNK_SIZE = 65536

TRANSFER_ACCEPTED = b"\x06"
TRANSFER_REJECTED = b"\x15"

DOWNLOAD_DIR = os.path.expanduser("~/Downloads")


def read_exact(conn, length):
    """Read exactly length bytes from a TCP connection."""
    data = bytearray()

    while len(data) < length:
        chunk = conn.recv(length - len(data))

        if not chunk:
            raise ConnectionError("Connection closed during transfer")

        data.extend(chunk)

    return bytes(data)


def file_hash(path):
    """Calculate a file's SHA-256 hash."""
    digest = hashlib.sha256()

    with open(path, "rb") as file:
        while chunk := file.read(CHUNK_SIZE):
            digest.update(chunk)

    return digest.digest()


def send_file(host, path, port=MESSAGE_PORT, progress=None, cancel_event=None):
    """Send an encrypted file to a peer."""
    filename = os.path.basename(path).encode("utf-8")

    if not filename or len(filename) > 65535:
        raise ValueError("Invalid filename")

    size = os.path.getsize(path)
    digest = file_hash(path)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(30)
        sock.connect((host, port))

        header = (
            FILE_PREFIX
            + len(filename).to_bytes(2, "big")
            + filename
            + size.to_bytes(8, "big")
            + digest
        )

        sock.sendall(header)

        with open(path, "rb") as file:
            sent = 0
            if progress:
                progress(0, size)
            while chunk := file.read(CHUNK_SIZE):
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("File transfer cancelled")
                nonce, ciphertext, tag = encrypt(MESSAGE_KEY, chunk)

                frame = (
                    len(ciphertext).to_bytes(4, "big")
                    + nonce
                    + tag
                    + ciphertext
                )

                sock.sendall(frame)
                sent += len(chunk)
                if progress:
                    progress(sent, size)

        response = read_exact(sock, 1)

        if response != TRANSFER_ACCEPTED:
            raise IOError("Receiver rejected the file transfer")


def _unique_path(filename):
    """Find a non-existing filename in the download directory."""
    name, extension = os.path.splitext(filename)
    path = os.path.join(DOWNLOAD_DIR, filename)

    counter = 1

    while os.path.exists(path):
        path = os.path.join(
            DOWNLOAD_DIR,
            f"{name} ({counter}){extension}"
        )
        counter += 1

    return path


def receive_file(conn, progress=None, cancel_event=None):
    """Receive, decrypt, verify, and save a file."""
    temporary_path = None

    try:
        filename_length = int.from_bytes(read_exact(conn, 2), "big")
        if filename_length == 0:
            raise ValueError("Empty filename")

        filename = read_exact(conn, filename_length).decode("utf-8")
        filename = os.path.basename(filename.replace("\\", "/"))

        if not filename or filename in (".", ".."):
            raise ValueError("Invalid filename")

        file_size = int.from_bytes(read_exact(conn, 8), "big")
        expected_hash = read_exact(conn, 32)

        os.makedirs(DOWNLOAD_DIR, exist_ok=True)

        digest = hashlib.sha256()
        received = 0
        if progress:
            progress(0, file_size)

        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=DOWNLOAD_DIR,
            prefix=".mymsg-",
            suffix=".part",
            delete=False
        ) as temporary:
            temporary_path = temporary.name

            while received < file_size:
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("File transfer cancelled")
                frame_length = int.from_bytes(read_exact(conn, 4), "big")

                if not 0 < frame_length <= CHUNK_SIZE:
                    raise ValueError("Invalid chunk length")

                if frame_length > file_size - received:
                    raise ValueError("Chunk exceeds declared file size")

                nonce = read_exact(conn, 16)
                tag = read_exact(conn, 32)
                ciphertext = read_exact(conn, frame_length)

                plaintext = decrypt(
                    MESSAGE_KEY, nonce, ciphertext, tag
                )

                if len(plaintext) != frame_length:
                    raise ValueError("Invalid decrypted chunk length")

                temporary.write(plaintext)
                digest.update(plaintext)
                received += len(plaintext)
                if progress:
                    progress(received, file_size)

        if digest.digest() != expected_hash:
            raise ValueError("File integrity check failed")

        destination = _unique_path(filename)
        os.replace(temporary_path, destination)
        temporary_path = None

        conn.sendall(TRANSFER_ACCEPTED)
        return destination

    except Exception:
        try:
            conn.sendall(TRANSFER_REJECTED)
        except OSError:
            pass

        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)

        raise
