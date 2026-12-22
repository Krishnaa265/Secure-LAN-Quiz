import shutil
import subprocess

from network import CERTIFICATE, PRIVATE_KEY, SERVER_NAME


def main():
    if CERTIFICATE.exists() and PRIVATE_KEY.exists():
        print("Certificate already exists. Copy only certs/host.crt to player laptops.")
        return
    openssl = shutil.which("openssl")
    if not openssl:
        raise SystemExit("OpenSSL was not found on PATH. See README.md for the plaintext practice mode.")
    CERTIFICATE.parent.mkdir(exist_ok=True)
    result = subprocess.run([
        openssl, "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-nodes", "-days", "365",
        "-subj", f"/CN={SERVER_NAME}", "-addext", f"subjectAltName=DNS:{SERVER_NAME}",
        "-keyout", str(PRIVATE_KEY), "-out", str(CERTIFICATE),
    ], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(result.stderr.strip() or "OpenSSL could not generate a certificate.")
    print("Created certs/host.crt and certs/host.key. Copy only host.crt to player laptops.")


if __name__ == "__main__":
    main()
