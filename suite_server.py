"""Gunicorn entry point for the production suite."""
import server
import full_runtime

application=full_runtime.install(server.application)
