"""Mean radiant temperature and UTCI from standard forecast fields.

UTCI (Universal Thermal Climate Index) is a "feels like" temperature for a
person outdoors. It combines air temperature, humidity, wind and mean radiant
temperature (MRT), the heat a body absorbs from sun, sky and ground.

Forecasts do not include MRT, so it is estimated from radiation following the
formulation used for ECMWF's ERA5-HEAT dataset (Di Napoli et al. 2020,
"Mean radiant temperature from global-scale numerical weather prediction
models", Int J Biometeorol 64:1233-1245). Open-Meteo provides no longwave
radiation, so downward longwave is estimated from air temperature, humidity
and cloud cover (Brutsaert 1975 clear-sky emissivity, linear cloud correction),
and upward longwave from the forecast ground surface temperature.
"""

from __future__ import annotations

import numpy as np
from pythermalcomfort.models import utci as _utci

SIGMA = 5.670374419e-8  # Stefan-Boltzmann constant, W m-2 K-4
ALBEDO = 0.2            # typical vegetated land surface
EPS_GROUND = 0.95       # ground emissivity
EPS_PERSON = 0.97       # emissivity of a clothed person
A_IR = 0.7              # shortwave absorptivity of a person
FA = 0.5                # view factor to sky (upper) and ground (lower) hemispheres


def vapour_pressure_hpa(td_c):
    return 6.112 * np.exp(17.67 * td_c / (td_c + 243.5))


def sky_longwave(t_c, td_c, cloud_pct):
    """Downward longwave radiation at the surface, W m-2."""
    tk = t_c + 273.15
    eps_clear = 1.24 * (vapour_pressure_hpa(td_c) / tk) ** (1 / 7)
    c = np.clip(cloud_pct / 100.0, 0.0, 1.0)
    return (eps_clear + (1 - eps_clear) * c) * SIGMA * tk**4


def mean_radiant_temperature(t, td, cloud, ghi, dni, dhi, dir_h, t_surface, shade=False):
    """MRT (degC) for a person standing outdoors.

    t, td, t_surface: air, dew point and ground surface temperature (degC)
    cloud: total cloud cover (%)
    ghi, dni, dhi, dir_h: global horizontal, direct normal, diffuse horizontal
        and direct horizontal shortwave radiation (W m-2, instantaneous)
    shade: if True, the person is out of direct sun (sky, ground and
        reflected light still count)
    """
    l_down = sky_longwave(t, td, cloud)
    l_up = EPS_GROUND * SIGMA * (t_surface + 273.15) ** 4 + (1 - EPS_GROUND) * l_down

    # Solar elevation from the ratio of direct horizontal to direct normal radiation.
    with np.errstate(divide="ignore", invalid="ignore"):
        sin_elev = np.where(dni > 1, np.clip(dir_h / dni, 0, 1), 0.0)
    elev = np.degrees(np.arcsin(sin_elev))
    fp = 0.308 * np.cos(np.radians(elev * (0.998 - elev**2 / 50000)))  # projected area factor
    beam = 0.0 if shade else fp * dni

    shortwave = (A_IR / EPS_PERSON) * (FA * dhi + FA * ALBEDO * ghi + beam)
    return ((FA * l_down + FA * l_up + shortwave) / SIGMA) ** 0.25 - 273.15


def utci(t, tr, wind10_ms, rh):
    """UTCI (degC). Inputs are clipped to the model's valid ranges."""
    t, tr, v, rh = (np.asarray(a, dtype=float) for a in (t, tr, wind10_ms, rh))
    out = np.full(np.broadcast(t, tr, v, rh).shape, np.nan)
    ok = ~(np.isnan(t) | np.isnan(tr) | np.isnan(v) | np.isnan(rh))
    if ok.any():
        tt = t[ok]
        res = _utci(tdb=tt, tr=np.clip(tr[ok], tt - 30, tt + 70), v=np.clip(v[ok], 0.5, 17),
                    rh=np.clip(rh[ok], 0, 100), limit_inputs=False, round_output=False)
        out[ok] = res.utci
    return out
