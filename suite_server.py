"""Gunicorn entry point for the production suite."""
import server
import full_runtime

application=full_runtime.install(server.application)

if full_runtime.enabled():
    import logging
    import threading
    def warm_reports():
        try:
            from qa.prepare_reports import prepare_production
            prepare_production()
        except Exception:
            logging.exception('历史报表预加载失败，将按需读取')
    threading.Thread(target=warm_reports,name='report-warmup',daemon=True).start()
