from __future__ import annotations

import numpy as np
import pytest

from teselaciones.tessellate import (
    assign_grid,
    assign_h3,
    assign_healpix,
)

def test_grid_origin_step_1deg():
    cells = assign_grid(np.array([0.0]), np.array([0.0]), 1.0)
    assert cells.tolist() == [90]


def test_grid_polo_norte_step_1deg():
    # Dec=90 debe caer en el último bin: j = 180
    cells = assign_grid(np.array([0.0]), np.array([90.0]), 1.0)
    assert cells.tolist() == [180]


def test_grid_polo_sur_step_1deg():
    cells = assign_grid(np.array([10.0]), np.array([-90.0]), 1.0)
    # i = 10, j = 0, K = 181 -> 10*181 + 0 = 1810
    assert cells.tolist() == [1810]


def test_grid_ra_wrap():
    # RA = 360 debe equivaler a RA = 0
    c_cero = assign_grid(np.array([0.0]), np.array([45.0]), 1.0)
    c_360 = assign_grid(np.array([360.0]), np.array([45.0]), 1.0)
    assert c_cero.tolist() == c_360.tolist()


def test_grid_dtype_and_shape():
    ra = np.array([0.0, 10.0, 200.0, 359.9])
    dec = np.array([0.0, 45.0, -45.0, 10.0])
    cells = assign_grid(ra, dec, 1.0)
    assert cells.dtype == np.int64
    assert cells.shape == (4,)


def test_grid_unicidad_por_celda():
    # Dos puntos dentro de la misma celda de 1° deben dar el mismo id.
    c1 = assign_grid(np.array([10.1]), np.array([20.1]), 1.0)
    c2 = assign_grid(np.array([10.9]), np.array([20.9]), 1.0)
    assert c1.tolist() == c2.tolist()

    # Dos puntos en celdas distintas deben dar ids distintos.
    c3 = assign_grid(np.array([11.1]), np.array([20.1]), 1.0)
    assert c1.tolist() != c3.tolist()


# ---------------------------------------------------------------------
# H3
# ---------------------------------------------------------------------

def test_h3_matches_library():
    import h3

    ra = np.array([0.0, 10.0, 100.0, 266.4])
    dec = np.array([0.0, 45.0, -60.0, -28.9])
    # h3 toma (lat, lng) = (dec, ra)
    expected = [h3.latlng_to_cell(float(d), float(r), 5) for r, d in zip(ra, dec)]

    got = assign_h3(ra, dec, 5)
    assert got.tolist() == expected


def test_h3_returns_hex_strings():
    got = assign_h3(np.array([0.0]), np.array([0.0]), 7)
    assert got.dtype == object
    assert isinstance(got[0], str)
    # Los H3 cells a res 7 empiezan siempre con "87..."
    assert got[0].startswith("87")


# ---------------------------------------------------------------------
# HEALPix
# ---------------------------------------------------------------------

def test_healpix_matches_library():
    import healpy as hp

    ra = np.array([0.0, 100.0, 200.0, 350.0])
    dec = np.array([0.0, -30.0, 60.0, -89.0])
    theta = np.deg2rad(90.0 - dec)
    phi = np.deg2rad(ra)
    expected = hp.ang2pix(128, theta, phi, nest=True)

    got = assign_healpix(ra, dec, 128)
    np.testing.assert_array_equal(got, expected)


def test_healpix_pixel_count_bounds():
    # Todos los pixels deben estar en [0, 12 * Nside^2).
    nside = 64
    rng = np.random.default_rng(42)
    ra = rng.uniform(0, 360, size=1000)
    dec = rng.uniform(-90, 90, size=1000)
    got = assign_healpix(ra, dec, nside)
    assert (got >= 0).all()
    assert (got < 12 * nside * nside).all()


def test_healpix_nested_parent_child():
    # En esquema NESTED: parent = pix >> 2. Probar que el pixel a Nside=128
    # dividido por 4 coincide con el pixel a Nside=64 (un nivel arriba).
    ra = np.array([123.4, 45.6, 200.0])
    dec = np.array([12.3, -45.6, 30.0])
    fine = assign_healpix(ra, dec, 128)
    coarse = assign_healpix(ra, dec, 64)
    np.testing.assert_array_equal(fine >> 2, coarse)


# ---------------------------------------------------------------------
# Consistencia entre teselaciones
# ---------------------------------------------------------------------

@pytest.mark.parametrize(
    "ra, dec",
    [(0.0, 0.0), (90.0, 30.0), (180.0, -45.0), (266.4, -28.9), (359.99, 89.99)],
)
def test_todas_las_asignaciones_se_ejecutan(ra, dec):
    """Smoke test: cada función devuelve un array del tamaño correcto."""
    ra_arr = np.array([ra])
    dec_arr = np.array([dec])

    g = assign_grid(ra_arr, dec_arr, 0.2)
    h = assign_h3(ra_arr, dec_arr, 6)
    p = assign_healpix(ra_arr, dec_arr, 256)

    assert g.shape == h.shape == p.shape == (1,)
