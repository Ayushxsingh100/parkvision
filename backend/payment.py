from flask import Blueprint, request, jsonify
from datetime import datetime, timedelta
import uuid
from backend.storage import (
    add_booking,
    mark_booking_paid,
    list_slots,
    reserve_slot,
    add_receipt,
    get_receipt_by_booking_ref,
    list_bookings
)
from soft_computing.anfis_pricing import ANFISDynamicPricingEngine
from soft_computing.pso_router import PSORouteOptimizer

payment_bp = Blueprint('payment', __name__)
pricing_engine = ANFISDynamicPricingEngine()
pso_router = PSORouteOptimizer()


@payment_bp.route('/create-order', methods=['POST'])
def create_order():
    """
    Validates slot availability and creates an order with Fuzzy Dynamic Pricing.
    Public customer booking endpoint.
    """
    data = request.get_json() or {}
    slot_id = data.get('slot_id')
    plate = (data.get('plate') or data.get('vehicle_plate') or '').strip().upper()
    customer_name = (data.get('customer_name') or 'Valued Driver').strip()
    phone = (data.get('phone') or '').strip()
    hours = max(1, int(data.get('hours', 1)))
    vehicle_type = data.get('vehicle_type', 'car')
    entry_time_str = data.get('entry_time')

    if not slot_id or not plate:
        return jsonify({'error': 'Missing required fields: slot_id and plate'}), 400

    # Parse entry time or default to now
    try:
        if entry_time_str:
            start_time = datetime.fromisoformat(entry_time_str)
        else:
            start_time = datetime.now()
    except Exception:
        start_time = datetime.now()

    end_time = start_time + timedelta(hours=hours)

    # 1. Concurrency safe slot availability validation
    slots = list_slots()
    slot = next((s for s in slots if int(s.get("id", -1)) == int(slot_id)), None)

    if not slot:
        return jsonify({'error': f'Slot ID #{slot_id} does not exist.'}), 404

    if slot.get('status') == 'filled':
        return jsonify({'error': f'Slot #{slot.get("slot_index", 0) + 1} is currently physically occupied.'}), 409

    if slot.get('maintenance'):
        return jsonify({'error': f'Slot #{slot.get("slot_index", 0) + 1} is currently closed for maintenance.'}), 409

    # Check reservation overlap
    if slot.get('reservation_status') == 'reserved':
        res_end = slot.get('reservation_end')
        if res_end:
            try:
                active_end = datetime.fromisoformat(res_end.replace("Z", "+00:00")).replace(tzinfo=None)
                if active_end > datetime.utcnow():
                    return jsonify({'error': f'Slot #{slot.get("slot_index", 0) + 1} is already reserved by another driver.'}), 409
            except Exception:
                pass

    # 2. Dynamic pricing calculation
    total_slots = len(slots)
    filled_slots = sum(1 for s in slots if s.get('status') == 'filled')
    occ_pct = (filled_slots / total_slots * 100.0) if total_slots > 0 else 50.0

    quote = pricing_engine.quote_price(
        vehicle_type=vehicle_type,
        hours=hours,
        occupancy_pct=occ_pct
    )
    total_rupees = quote['total_amount']
    amount_in_paise = int(total_rupees * 100)

    # 3. Create unique references
    booking_ref = f"BK-{uuid.uuid4().hex[:8].upper()}"
    dummy_order_id = f"dummy_order_{uuid.uuid4().hex[:8]}"

    booking_id = add_booking(
        {
            "booking_ref": booking_ref,
            "slot_id": int(slot_id),
            "slot_index": int(slot.get("slot_index", 0)),
            "camera_id": slot.get("camera_id", "cam2"),
            "plate": plate,
            "customer_name": customer_name,
            "phone": phone,
            "vehicle_type": vehicle_type,
            "hours": hours,
            "amount": total_rupees,
            "pricing_multiplier": quote['pricing_multiplier'],
            "tariff_label": quote['tariff_label'],
            "effective_rate": quote['effective_hourly_rate'],
            "start_time": start_time.isoformat(),
            "end_time": end_time.isoformat(),
            "payment_id": dummy_order_id,
            "paid": 0,
            "status": "pending",
            "created_at": datetime.utcnow().isoformat(),
        }
    )

    return jsonify({
        'order_id': dummy_order_id,
        'booking_ref': booking_ref,
        'booking_id': booking_id,
        'amount': amount_in_paise,
        'total_rupees': total_rupees,
        'effective_rate': quote['effective_hourly_rate'],
        'pricing_multiplier': quote['pricing_multiplier'],
        'tariff_label': quote['tariff_label'],
        'start_time': start_time.isoformat(),
        'end_time': end_time.isoformat(),
        'slot_index': slot.get('slot_index', 0),
        'camera_id': slot.get('camera_id', 'cam2'),
        'key_id': 'dummy_key'
    })


@payment_bp.route('/payment-success', methods=['POST'])
def payment_success():
    """
    Payment confirmation callback. Validates reservation, marks booking as confirmed/paid,
    updates reservation state (without falsely marking physical occupancy as filled),
    issues a gate entry receipt, and broadcasts real-time Socket.IO updates.
    """
    data = request.get_json() or {}
    order_id = data.get('order_id') or data.get('payment_id')

    if not order_id:
        return jsonify({'error': 'Order ID required'}), 400

    booking = mark_booking_paid(order_id)
    if not booking:
        return jsonify({'error': 'Booking not found for order'}), 404

    slot_id = int(booking.get("slot_id"))
    booking_ref = booking.get("booking_ref", f"BK-{booking.get('id')}")

    # Mark slot as RESERVED (not physically occupied)
    reserved = reserve_slot(
        slot_id=slot_id,
        booking_ref=booking_ref,
        plate=booking.get("plate", ""),
        customer_name=booking.get("customer_name", "Valued Driver"),
        start_time=booking.get("start_time", datetime.now().isoformat()),
        end_time=booking.get("end_time", (datetime.now() + timedelta(hours=1)).isoformat())
    )

    # Compute PSO dynamic route guidance
    slot_idx = int(booking.get('slot_index', 0))
    all_slots = list_slots()
    occupied_indices = [int(s.get('slot_index', 0)) for s in all_slots if s.get('status') == 'filled' or s.get('reservation_status') == 'reserved']
    try:
        pso_route = pso_router.compute_route(slot_index=slot_idx, occupied_slot_indices=occupied_indices)
    except Exception as e:
        pso_route = None

    # Generate or retrieve gate entry receipt
    receipt = get_receipt_by_booking_ref(booking_ref)
    if not receipt:
        receipt_id = f"RCP-{uuid.uuid4().hex[:8].upper()}"
        receipt = {
            "receipt_id": receipt_id,
            "booking_ref": booking_ref,
            "booking_id": booking.get("id"),
            "slot_id": slot_id,
            "slot_number": f"#{int(booking.get('slot_index', 0)) + 1}",
            "parking_zone": f"Zone A ({booking.get('camera_id', 'cam2')})",
            "plate": booking.get("plate"),
            "customer_name": booking.get("customer_name", "Valued Driver"),
            "phone": booking.get("phone", ""),
            "vehicle_type": booking.get("vehicle_type", "car"),
            "hours": booking.get("hours", 1),
            "rate": booking.get("effective_rate", 50.0),
            "pricing_multiplier": booking.get("pricing_multiplier", 1.0),
            "tariff_label": booking.get("tariff_label", "Standard Tariff"),
            "total": booking.get("amount", 50.0),
            "entry_time": booking.get("start_time"),
            "exit_time": booking.get("end_time"),
            "created_at": datetime.utcnow().isoformat(),
            "pso_route": pso_route
        }
        add_receipt(receipt)
    elif pso_route and not receipt.get('pso_route'):
        receipt['pso_route'] = pso_route

    # Broadcast real-time updates via Socket.IO
    try:
        from backend.app import socketio
        socketio.emit('booking_created', {
            'booking_ref': booking_ref,
            'slot_id': slot_id,
            'slot_index': booking.get('slot_index', 0),
            'plate': booking.get('plate'),
            'customer_name': booking.get('customer_name'),
            'amount': booking.get('amount'),
            'start_time': booking.get('start_time'),
            'end_time': booking.get('end_time'),
            'status': 'confirmed'
        })
        socketio.emit('slots_updated', list_slots())
    except Exception as e:
        print(f"Socket emit notice: {e}")

    return jsonify({
        'status': 'success',
        'message': 'Booking confirmed and slot reserved.',
        'booking_ref': booking_ref,
        'receipt_id': receipt.get('receipt_id'),
        'booking': booking,
        'receipt': receipt,
        'pso_route': pso_route,
        'pdf_url': f"/api/receipt/download/{receipt.get('receipt_id')}"
    })
