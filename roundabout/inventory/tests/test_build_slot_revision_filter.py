"""
# Copyright (C) 2019-2020 Woods Hole Oceanographic Institution
#
# This file is part of the Roundabout Database project ("RDB" or
# "ooicgsn-roundabout").
#
# ooicgsn-roundabout is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 2 of the License, or
# (at your option) any later version.
#
# ooicgsn-roundabout is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with ooicgsn-roundabout in the COPYING.md file at the project root.
# If not, see <http://www.gnu.org/licenses/>.
"""

# Tests for Item 6: filtering available Inventory for a Build slot by the
# Part Revision pinned on that slot (AssemblyPart.revision).

import pytest
from django.test import RequestFactory
from django.urls import resolve, reverse

from roundabout.assemblies.models import Assembly, AssemblyPart, AssemblyRevision
from roundabout.builds.models import Build
from roundabout.inventory.models import Inventory
from roundabout.inventory.views import (
    InventoryAjaxByAssemblyPartListView,
    load_inventory_navtree,
)
from roundabout.locations.models import Location
from roundabout.parts.models import Part, PartType, Revision

pytestmark = pytest.mark.django_db


@pytest.fixture
def slot_setup(db):
    part_type = PartType.objects.create(name="Instrument")
    part = Part.objects.create(name="Widget", part_number="B6-1", part_type=part_type)
    rev_a = Revision.objects.create(part=part, revision_code="A")
    rev_b = Revision.objects.create(part=part, revision_code="B")

    location = Location.objects.create(name="Lab", root_type="Land")
    assembly = Assembly.objects.create(name="Mooring")
    assembly_revision = AssemblyRevision.objects.create(
        assembly=assembly, revision_code="A"
    )
    build = Build.objects.create(
        build_number="00001",
        assembly=assembly,
        assembly_revision=assembly_revision,
        location=location,
    )

    item_a = Inventory.objects.create(
        serial_number="ITEM-A", part=part, revision=rev_a, location=location
    )
    item_b = Inventory.objects.create(
        serial_number="ITEM-B", part=part, revision=rev_b, location=location
    )
    item_none = Inventory.objects.create(
        serial_number="ITEM-NONE", part=part, revision=None, location=location
    )
    return {
        "part": part,
        "rev_a": rev_a,
        "rev_b": rev_b,
        "location": location,
        "assembly_revision": assembly_revision,
        "build": build,
        "item_a": item_a,
        "item_b": item_b,
        "item_none": item_none,
    }


def _available_items(assembly_part, slot_setup):
    view = InventoryAjaxByAssemblyPartListView()
    view.request = RequestFactory().get("/")
    view.kwargs = {
        "pk": assembly_part.id,
        "location_pk": slot_setup["location"].id,
        "build_pk": slot_setup["build"].id,
    }
    context = view.get_context_data()
    return set(context["inventory_items"].values_list("serial_number", flat=True))


def test_pinned_slot_shows_only_matching_revision(slot_setup):
    assembly_part = AssemblyPart.objects.create(
        assembly_revision=slot_setup["assembly_revision"],
        part=slot_setup["part"],
        order="w",
    )
    assembly_part.revisions.add(slot_setup["rev_a"])
    assert _available_items(assembly_part, slot_setup) == {"ITEM-A"}


def test_unpinned_slot_hides_nothing(slot_setup):
    assembly_part = AssemblyPart.objects.create(
        assembly_revision=slot_setup["assembly_revision"],
        part=slot_setup["part"],
        order="w",
    )
    assert _available_items(assembly_part, slot_setup) == {
        "ITEM-A",
        "ITEM-B",
        "ITEM-NONE",
    }


def test_accepts_inventory_revision_helper(slot_setup):
    pinned = AssemblyPart.objects.create(
        assembly_revision=slot_setup["assembly_revision"],
        part=slot_setup["part"],
        order="w",
    )
    pinned.revisions.add(slot_setup["rev_a"])
    legacy = AssemblyPart.objects.create(
        assembly_revision=slot_setup["assembly_revision"],
        part=slot_setup["part"],
        order="w2",
    )
    assert pinned.accepts_inventory_revision(slot_setup["item_a"]) is True
    assert pinned.accepts_inventory_revision(slot_setup["item_b"]) is False
    assert pinned.accepts_inventory_revision(slot_setup["item_none"]) is False
    assert legacy.accepts_inventory_revision(slot_setup["item_b"]) is True


def test_multi_revision_slot_and_build_flag(slot_setup):
    ap = AssemblyPart.objects.create(
        assembly_revision=slot_setup["assembly_revision"],
        part=slot_setup["part"],
        order="multi",
    )
    ap.revisions.set([slot_setup["rev_a"], slot_setup["rev_b"]])
    assert _available_items(ap, slot_setup) == {"ITEM-A", "ITEM-B"}

    item_b = slot_setup["item_b"]
    item_b.assembly_part = ap
    item_b.build = slot_setup["build"]
    assert item_b.has_revision_mismatch() is False
    # Removing B from the slot flags the already-built unit; it stays attached.
    ap.revisions.remove(slot_setup["rev_b"])
    assert item_b.has_revision_mismatch() is True


def test_build_lists_revision_mismatch_items(slot_setup):
    ap = AssemblyPart.objects.create(
        assembly_revision=slot_setup["assembly_revision"],
        part=slot_setup["part"],
        order="mismatch",
    )
    ap.revisions.set([slot_setup["rev_a"], slot_setup["rev_b"]])
    build = slot_setup["build"]
    for key in ("item_a", "item_b", "item_none"):
        item = slot_setup[key]
        item.build, item.assembly_part = build, ap
        item.save()
    assert build.get_revision_mismatch_items() == [slot_setup["item_none"]]

    # Shrinking the slot to {A} flags B as well; the items stay attached.
    ap.revisions.set([slot_setup["rev_a"]])
    flagged = {i.serial_number for i in build.get_revision_mismatch_items()}
    assert flagged == {"ITEM-B", "ITEM-NONE"}

    # Empty set = any revision: nothing flagged.
    ap.revisions.clear()
    assert build.get_revision_mismatch_items() == []


def test_navtree_build_ids_match_per_build_check(slot_setup):
    ap = AssemblyPart.objects.create(
        assembly_revision=slot_setup["assembly_revision"],
        part=slot_setup["part"],
        order="nav",
    )
    build = slot_setup["build"]
    for key in ("item_a", "item_b", "item_none"):
        item = slot_setup[key]
        item.build, item.assembly_part = build, ap
        item.save()

    assert Build.ids_with_revision_mismatch() == set()  # empty set = any
    ap.revisions.set([slot_setup["rev_a"], slot_setup["rev_b"]])
    assert Build.ids_with_revision_mismatch() == {build.id}  # blank item
    ap.revisions.set([slot_setup["rev_a"]])
    assert Build.ids_with_revision_mismatch() == {build.id}
    slot_setup["item_b"].build = None
    slot_setup["item_b"].assembly_part = None
    slot_setup["item_b"].save()
    slot_setup["item_none"].build = None
    slot_setup["item_none"].assembly_part = None
    slot_setup["item_none"].save()
    assert Build.ids_with_revision_mismatch() == set()  # only BAT-A (allowed) left


def test_navtree_item_ids_match_per_item_check(slot_setup):
    ap = AssemblyPart.objects.create(
        assembly_revision=slot_setup["assembly_revision"],
        part=slot_setup["part"],
        order="nav-items",
    )
    build = slot_setup["build"]
    for key in ("item_a", "item_b", "item_none"):
        item = slot_setup[key]
        item.build, item.assembly_part = build, ap
        item.save()

    assert Build.inventory_ids_with_revision_mismatch(build.id) == set()
    ap.revisions.set([slot_setup["rev_a"]])
    expected = {slot_setup["item_b"].id, slot_setup["item_none"].id}
    assert Build.inventory_ids_with_revision_mismatch(build.id) == expected
    assert Build.inventory_ids_with_revision_mismatch() == expected
    assert Build.inventory_ids_with_revision_mismatch(build.id + 1000) == set()


def test_blank_revision_item_only_offered_to_unrestricted_slot(slot_setup):
    restricted = AssemblyPart.objects.create(
        assembly_revision=slot_setup["assembly_revision"],
        part=slot_setup["part"],
        order="restricted",
    )
    restricted.revisions.set([slot_setup["rev_a"], slot_setup["rev_b"]])
    unrestricted = AssemblyPart.objects.create(
        assembly_revision=slot_setup["assembly_revision"],
        part=slot_setup["part"],
        order="unrestricted",
    )
    assert "ITEM-NONE" not in _available_items(restricted, slot_setup)
    assert "ITEM-NONE" in _available_items(unrestricted, slot_setup)


def _navtree_links(user, **params):
    """Render the Inventory nav tree and return its <a> elements as strings."""
    url = reverse("inventory:ajax_load_inventory_navtree")
    request = RequestFactory().get(url, params)
    request.resolver_match = resolve(url)
    request.user = user
    html = load_inventory_navtree(request).content.decode("utf-8")
    return [chunk.split("</a>")[0] for chunk in html.split("<a ")[1:]]


def test_navtree_renders_mismatch_marker_on_build_and_serial(
    slot_setup, django_user_model
):
    user = django_user_model.objects.create_user(username="tree", password="x")
    build = slot_setup["build"]
    slots = []
    for key in ("item_a", "item_b"):
        slot = AssemblyPart.objects.create(
            assembly_revision=slot_setup["assembly_revision"],
            part=slot_setup["part"],
            order=key,
        )
        item = slot_setup[key]
        item.build, item.assembly_part = build, slot
        item.save()
        slots.append(slot)

    def marked():
        build_link = next(
            a for a in _navtree_links(user) if 'data-node-type="builds"' in a
        )
        item_links = _navtree_links(user, id="builds_%s" % build.id)
        serials = {
            serial
            for serial in ("ITEM-A", "ITEM-B")
            for a in item_links
            if serial in a and "Revision mismatch" in a
        }
        return "Revision mismatch" in build_link, serials

    assert marked() == (False, set())
    for slot in slots:
        slot.revisions.set([slot_setup["rev_a"]])
    assert marked() == (True, {"ITEM-B"})
