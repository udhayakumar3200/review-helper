"""Prints a new SECRET_KEY for encrypting client tokens. Put it in .env and never change it afterwards."""
from cryptography.fernet import Fernet

print(Fernet.generate_key().decode())
