"""Choose a Thread network from Matter or a configured or manual OTBR."""

import probatio
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_CREATE_DASHBOARD,
    CONF_INTERVAL,
    CONF_LINKS,
    CONF_MATTER,
    CONF_PAN,
    CONF_URL,
    DEFAULT_INTERVAL,
    DOMAIN,
)
from .dashboard import async_create_dashboard, async_has_dashboard, dashboard_supported
from .matter import networks, pan_id
from .otbr import OtbrClient, OtbrError, UnsupportedActions


def _options_schema(values, *, otbr: bool, dashboard: bool | None) -> dict:
    fields = {
        probatio.Required(
            CONF_INTERVAL, default=values.get(CONF_INTERVAL, DEFAULT_INTERVAL)
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=1,
                max=60,
                step=1,
                mode=selector.NumberSelectorMode.BOX,
                unit_of_measurement="min",
            )
        )
    }
    if otbr:
        fields[probatio.Required(CONF_MATTER, default=values.get(CONF_MATTER, True))] = (
            selector.BooleanSelector()
        )
    fields[probatio.Required(CONF_LINKS, default=values.get(CONF_LINKS, False))] = (
        selector.BooleanSelector()
    )
    if dashboard is not None:
        fields[
            probatio.Required(
                CONF_CREATE_DASHBOARD, default=values.get(CONF_CREATE_DASHBOARD, dashboard)
            )
        ] = selector.BooleanSelector()
    return fields


class ThreadMeshConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    _url = ""
    _pan: str | None = None

    async def async_step_user(self, user_input=None):
        routers = {
            e.entry_id: e
            for e in self.hass.config_entries.async_entries("otbr")
            if e.data.get("url") and not e.disabled_by
        }
        found = networks(self.hass)
        choices = [
            {"value": key, "label": f"{entry.title} · OTBR"} for key, entry in routers.items()
        ] + [
            {"value": f"matter:{pan}", "label": f"{name} (…{pan[-6:]}) · Matter"}
            for pan, name in found.items()
        ]
        if not choices and user_input is None:
            return await self.async_step_setup()
        choices.append({"value": "manual", "label": "Manual OTBR URL"})
        if user_input is not None:
            source = user_input["source"]
            if source.startswith("matter:"):
                self._pan = source.removeprefix("matter:")
                return await self.async_step_setup()
            if source == "manual" or source in routers:
                self._url = routers[source].data["url"] if source in routers else ""
                return await self.async_step_setup()
            return self.async_abort(reason="source_unavailable")

        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        "source", default=choices[0]["value"]
                    ): selector.SelectSelector(selector.SelectSelectorConfig(options=choices))
                }
            ),
        )

    async def async_step_setup(self, user_input=None):
        errors = {}
        if user_input is not None:
            options = dict(user_input)
            if self._pan:
                name = networks(self.hass).get(self._pan)
                if not name:
                    return self.async_abort(reason="source_unavailable")
                return await self._create(
                    f"matter_{self._pan}",
                    f"{name} · {self._pan[-6:]}",
                    {CONF_PAN: self._pan},
                    options,
                )

            url = options.pop(CONF_URL).strip().rstrip("/")
            try:
                client = OtbrClient(async_get_clientsession(self.hass), url)
                node = await client.node()
                ext = str(node.get("extAddress") or "").lower()
                if len(ext) != 16 or any(c not in "0123456789abcdef" for c in ext):
                    raise OtbrError("Invalid border router address")
                await client.check_actions()
            except UnsupportedActions:
                errors["base"] = "unsupported_actions"
            except OtbrError:
                errors["base"] = "cannot_connect"
            else:
                data = {CONF_URL: url}
                if pan := pan_id(node.get("extPanId")):
                    data[CONF_PAN] = pan
                return await self._create(
                    ext, node.get("networkName") or "Thread Mesh", data, options
                )

        values = user_input or {}
        fields = {}
        if not self._pan:
            fields[probatio.Required(CONF_URL, default=values.get(CONF_URL, self._url))] = str
        fields.update(
            _options_schema(
                values,
                otbr=not self._pan,
                dashboard=True if dashboard_supported(self.hass) else None,
            )
        )
        return self.async_show_form(
            step_id="setup", data_schema=probatio.Schema(fields), errors=errors
        )

    async def _create(self, unique_id, title, data, options):
        await self.async_set_unique_id(unique_id)
        pan = data.get(CONF_PAN)
        for entry in self._async_current_entries():
            if entry.unique_id == unique_id and entry.data.get(CONF_PAN) not in (None, pan):
                return self.async_abort(reason="network_changed")
            if pan and entry.data.get(CONF_PAN) == pan and entry.unique_id != unique_id:
                return self.async_abort(reason="already_configured")
        self._abort_if_unique_id_configured(updates=data)
        return self.async_create_entry(
            title=title,
            data=data,
            options=options,
            description="dashboard" if options.get(CONF_CREATE_DASHBOARD) else "manual",
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return ThreadMeshOptionsFlow()


class ThreadMeshOptionsFlow(config_entries.OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        entry = self.config_entry
        errors = {}
        if user_input is not None:
            options = dict(user_input)
            if not options.pop(CONF_CREATE_DASHBOARD, False) or await async_create_dashboard(
                self.hass, entry
            ):
                return self.async_create_entry(title="", data=options)
            errors["base"] = "dashboard_failed"

        offer = dashboard_supported(self.hass) and not await async_has_dashboard(self.hass, entry)
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                _options_schema(
                    user_input or entry.options,
                    otbr=CONF_URL in entry.data,
                    dashboard=False if offer else None,
                )
            ),
            errors=errors,
        )
