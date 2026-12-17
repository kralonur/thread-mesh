"""Set up Thread Mesh with the border router's REST API URL."""

import probatio
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_INTERVAL, CONF_LINKS, CONF_MATTER, CONF_URL, DEFAULT_INTERVAL, DOMAIN
from .otbr import OtbrClient, OtbrError


def _options_schema(interval: int, matter: bool, links: bool) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(CONF_INTERVAL, default=interval): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=1,
                    max=60,
                    step=1,
                    mode=selector.NumberSelectorMode.BOX,
                    unit_of_measurement="min",
                )
            ),
            probatio.Required(CONF_MATTER, default=matter): selector.BooleanSelector(),
            probatio.Required(CONF_LINKS, default=links): selector.BooleanSelector(),
        }
    )


class ThreadMeshConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            url = user_input[CONF_URL].strip().rstrip("/")
            try:
                node = await OtbrClient(async_get_clientsession(self.hass), url).node()
                ext = str(node["extAddress"]).lower()
            except (OtbrError, KeyError, TypeError):
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(ext)
                self._abort_if_unique_id_configured(updates={CONF_URL: url})
                return self.async_create_entry(
                    title=node.get("networkName") or "Thread Mesh",
                    data={CONF_URL: url},
                    options={
                        CONF_INTERVAL: user_input[CONF_INTERVAL],
                        CONF_MATTER: user_input[CONF_MATTER],
                        CONF_LINKS: user_input[CONF_LINKS],
                    },
                )
        default = (user_input or {}).get(CONF_URL) or next(
            (e.data.get("url") for e in self.hass.config_entries.async_entries("otbr")), ""
        ).strip()
        schema = probatio.Schema({probatio.Required(CONF_URL, default=default): str}).extend(
            _options_schema(DEFAULT_INTERVAL, True, False).schema
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return ThreadMeshOptionsFlow()


class ThreadMeshOptionsFlow(config_entries.OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        opts = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(
                opts.get(CONF_INTERVAL, DEFAULT_INTERVAL),
                opts.get(CONF_MATTER, True),
                opts.get(CONF_LINKS, False),
            ),
        )
