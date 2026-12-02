ARG BASE_IMAGE
FROM ${BASE_IMAGE}
COPY backend/app/services/desktop_automation /app/app/services/desktop_automation
COPY backend/app/core/agent_management_scope.py /app/app/core/agent_management_scope.py
COPY backend/app/api/desktop_automation.py /app/app/api/desktop_automation.py
COPY deploy/desktop-automation/entrypoint.sh /app/desktop-automation-entrypoint.sh
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s CMD python -c "import json, urllib.request; result=json.load(urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)); assert result.get('ready') is True"
ENTRYPOINT ["/bin/sh", "/app/desktop-automation-entrypoint.sh"]
