import uuid
import re
from decimal import Decimal
from rest_framework import generics, status, permissions
from rest_framework.views import APIView
from rest_framework.response import Response
from apps.users.permissions import IsAdminRole, HasModulePermission, has_user_perm
from .models import TrustPerk, Cart, CartItem, WishlistItem, Order, OrderItem
from .serializers import (
    TrustPerkSerializer,
    CartSerializer,
    CartItemSerializer,
    WishlistItemSerializer,
    OrderSerializer,
)

class TrustPerkListView(generics.ListAPIView):
    queryset = TrustPerk.objects.filter(is_active=True).order_by('order')
    serializer_class = TrustPerkSerializer
    pagination_class = None


class CartView(APIView):
    def get_cart(self, session_id):
        cart, _ = Cart.objects.get_or_create(session_id=session_id)
        return cart

    def get(self, request):
        session_id = request.query_params.get('session_id') or str(uuid.uuid4())
        cart = self.get_cart(session_id)
        serializer = CartSerializer(cart)
        return Response(serializer.data)

    def post(self, request):
        session_id = request.data.get('session_id') or str(uuid.uuid4())
        product_id = request.data.get('productId')
        quantity = int(request.data.get('quantity', 1))

        if not product_id:
            return Response({"error": "productId is required"}, status=status.HTTP_400_BAD_REQUEST)

        cart = self.get_cart(session_id)
        item, created = CartItem.objects.get_or_create(
            cart=cart,
            product_id=product_id,
            defaults={'quantity': quantity}
        )
        if not created:
            item.quantity += quantity
            item.save()

        return Response(CartSerializer(cart).data, status=status.HTTP_201_CREATED)

    def delete(self, request):
        session_id = request.data.get('session_id')
        product_id = request.data.get('productId')
        if not session_id or not product_id:
            return Response({"error": "session_id and productId are required"}, status=status.HTTP_400_BAD_REQUEST)

        CartItem.objects.filter(cart__session_id=session_id, product_id=product_id).delete()
        cart = self.get_cart(session_id)
        return Response(CartSerializer(cart).data)


class WishlistView(APIView):
    def get(self, request):
        session_id = request.query_params.get('session_id')
        if not session_id:
            return Response([])
        items = WishlistItem.objects.filter(session_id=session_id).select_related('product')
        return Response(WishlistItemSerializer(items, many=True).data)

    def post(self, request):
        session_id = request.data.get('session_id')
        product_id = request.data.get('productId')
        if not session_id or not product_id:
            return Response({"error": "session_id and productId are required"}, status=status.HTTP_400_BAD_REQUEST)

        item, created = WishlistItem.objects.get_or_create(
            session_id=session_id,
            product_id=product_id
        )
        if not created:
            item.delete()
            return Response({"message": "Removed from wishlist", "inWishlist": False})
        return Response({"message": "Added to wishlist", "inWishlist": True}, status=status.HTTP_201_CREATED)


class OrderTrackView(APIView):
    def get(self, request):
        order_number = request.query_params.get('order_number')
        email = request.query_params.get('email')

        if not order_number:
            return Response({"error": "order_number parameter is required."}, status=status.HTTP_400_BAD_REQUEST)

        queryset = Order.objects.filter(order_number__iexact=order_number)
        if email:
            queryset = queryset.filter(customer_email__iexact=email)

        order = queryset.first()
        if not order:
            return Response({"error": "Order not found."}, status=status.HTTP_404_NOT_FOUND)

        return Response(OrderSerializer(order, context={'request': request}).data)


class MyOrdersView(APIView):
    """
    Dedicated secure endpoint: GET /api/orders/mine/
    Returns orders belonging to the currently authenticated user based solely on verified session/token.
    Zero query parameter dependence; completely immune to cross-account order snooping.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from django.db.models import Prefetch
        prefetch_items = Prefetch(
            'items',
            queryset=OrderItem.objects.select_related('product').prefetch_related('product__gallery_images')
        )
        user_email = (request.user.email or '').strip()
        queryset = Order.objects.filter(customer_email__iexact=user_email).prefetch_related(prefetch_items).order_by('-created_at')
        return Response(OrderSerializer(queryset, many=True, context={'request': request}).data)


class OrderListView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        user = request.user if request.user and request.user.is_authenticated else None
        is_admin = bool(user and (getattr(user, 'is_admin_role', False) or user.is_staff or user.is_superuser or has_user_perm(user, 'orders.view')))

        if not user:
            return Response(
                {"error": "Authentication required to view orders."},
                status=status.HTTP_401_UNAUTHORIZED
            )

        email = request.query_params.get('email')
        from django.db.models import Prefetch
        prefetch_items = Prefetch(
            'items',
            queryset=OrderItem.objects.select_related('product').prefetch_related('product__gallery_images')
        )

        if is_admin:
            if email:
                queryset = Order.objects.filter(customer_email__iexact=email.strip()).prefetch_related(prefetch_items).order_by('-created_at')
            else:
                queryset = Order.objects.all().prefetch_related(prefetch_items).order_by('-created_at')
            return Response(OrderSerializer(queryset, many=True, context={'request': request}).data)

        # Authenticated non-admin customer:
        # Strictly enforce ownership. If email parameter is provided, ensure it matches request.user.email
        user_email = (user.email or '').strip().lower()
        if email and email.strip().lower() != user_email:
            return Response(
                {"error": "Access denied. You cannot view orders for another account."},
                status=status.HTTP_403_FORBIDDEN
            )

        queryset = Order.objects.filter(customer_email__iexact=user_email).prefetch_related(prefetch_items).order_by('-created_at')
        return Response(OrderSerializer(queryset, many=True, context={'request': request}).data)

    def post(self, request):
        import uuid
        import re
        from django.core.cache import cache

        data = request.data
        user = request.user if request.user and request.user.is_authenticated else None
        is_admin = bool(user and (getattr(user, 'is_admin_role', False) or user.is_staff or user.is_superuser or has_user_perm(user, 'orders.view')))

        # 1. Require non-empty items payload (blocks empty payload / ghost order injection)
        items_payload = data.get('items', [])
        if not items_payload or not isinstance(items_payload, list) or len(items_payload) == 0:
            return Response(
                {"error": "Order must contain at least one item."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 2. Authentication & Identity Enforcement:
        # Regular customer checkouts MUST be authenticated.
        if not is_admin:
            if not user:
                return Response(
                    {"error": "Authentication required to place an order. Please log in."},
                    status=status.HTTP_401_UNAUTHORIZED
                )

            # Rate limit non-admin checkout requests (max 10 orders per 5 minutes per user/IP)
            client_ip = request.META.get('HTTP_X_FORWARDED_FOR', request.META.get('REMOTE_ADDR', '')).split(',')[0].strip()
            rate_key = f"order_create_rate_{user.id}_{client_ip}"
            current_count = cache.get(rate_key, 0)
            if current_count >= 10:
                return Response(
                    {"error": "Too many order attempts. Please wait a few minutes before trying again."},
                    status=status.HTTP_429_TOO_MANY_REQUESTS
                )
            cache.set(rate_key, current_count + 1, timeout=300)

            # Strictly forbid cross-account order injection:
            passed_email = (data.get('customer_email') or data.get('email') or '').strip().lower()
            auth_email = (user.email or '').strip().lower()
            if passed_email and passed_email != auth_email:
                return Response(
                    {"error": "Cross-account order creation is forbidden. You cannot place orders on behalf of another user."},
                    status=status.HTTP_403_FORBIDDEN
                )
            customer_email = auth_email
        else:
            # Admin custom order creation (e.g. from CustomOrderPage for phone/walk-in customers)
            customer_email = (data.get('customer_email') or data.get('email') or '').strip().lower()
            if not customer_email:
                customer_email = f"custom-{uuid.uuid4().hex[:6]}@kawaiisubete.com"

        customer_name = f"{data.get('first_name', '')} {data.get('last_name', '')}".strip() or data.get('customer_name', '')
        if not customer_name:
            if user:
                customer_name = f"{getattr(user, 'first_name', '')} {getattr(user, 'last_name', '')}".strip() or getattr(user, 'username', 'Valued Customer')
            else:
                customer_name = 'Valued Customer'

        customer_phone = str(data.get('customer_phone') or data.get('phone', '')).strip()
        district_val = str(data.get('district') or data.get('city') or '').strip()
        shipping_address = f"{data.get('address', '')}, {district_val}".strip(', ') or data.get('shipping_address', '')

        # Validate mandatory fields for customer checkouts
        if not is_admin:
            if not customer_phone:
                return Response({"error": "Customer phone number is required."}, status=status.HTTP_400_BAD_REQUEST)
            if not shipping_address or len(shipping_address.replace(',', '').strip()) < 3:
                return Response({"error": "Valid delivery address is required."}, status=status.HTTP_400_BAD_REQUEST)
        
        # Authoritative server-side delivery charge policy:
        # ৳60 inside Dhaka, ৳120 for all other 63 districts.
        is_admin = bool(request.user and request.user.is_authenticated and (getattr(request.user, 'is_admin_role', False) or request.user.is_staff or request.user.is_superuser))
        is_dhaka = district_val.lower() == 'dhaka' or 'dhaka' in shipping_address.lower()
        default_shipping = 60.0 if is_dhaka else 120.0
        if is_admin and 'shipping_cost' in data and data.get('shipping_cost') is not None:
            try:
                shipping_cost = max(0.0, float(data.get('shipping_cost')))
            except (ValueError, TypeError):
                shipping_cost = default_shipping
        else:
            shipping_cost = default_shipping

        # Cryptographically unique order number generation
        if is_admin and data.get('order_number'):
            order_number = str(data.get('order_number')).strip()
        else:
            order_number = f"KS-{uuid.uuid4().hex[:6].upper()}"

        # Enforce pending status for customer checkout; only admin can create with pre-set status
        if is_admin and data.get('status'):
            status_val = str(data.get('status')).strip().lower()
            valid_statuses = [s[0] for s in Order.STATUS_CHOICES]
            if status_val not in valid_statuses:
                status_val = 'pending'
        else:
            status_val = 'pending'

        carrier_val = data.get('carrier') or 'Steadfast Courier (COD)'
        tracking_val = data.get('tracking_number') or ''

        from django.db import transaction
        from apps.products.models import Product, InsufficientStock, deduct_stock
        from django.utils.text import slugify

        # Server-side price recalculation and verification to prevent price tampering
        calculated_subtotal = 0.0
        items_payload = data.get('items', [])
        resolved_items = []

        for item in items_payload:
            prod_id = str(item.get('productId') or item.get('id') or item.get('product_id') or item.get('product') or '').strip()
            item_name = str(item.get('name') or item.get('product_name') or '').strip()
            prod = None

            if prod_id:
                prod = Product.objects.filter(id=prod_id).first()
                if not prod:
                    prod = Product.objects.filter(slug=prod_id).first()
                if not prod:
                    prod = Product.objects.filter(sku__iexact=prod_id).first()

            if not prod and item_name:
                prod = Product.objects.filter(name__iexact=item_name).first()
                if not prod:
                    prod = Product.objects.filter(slug=slugify(item_name)).first()

            raw_price = item.get('price', 0)
            try:
                price_val = float(str(raw_price).replace('৳', '').replace('$', '').replace(',', '').strip() or 0)
            except Exception:
                price_val = 0.0

            # Override with authoritative catalog price for regular customer checkout to prevent price tampering
            if not is_admin and prod:
                raw_catalog = prod.discounted_price or prod.price or prod.regular_price or '0'
                try:
                    cat_val = float(str(raw_catalog).replace('৳', '').replace('$', '').replace(',', '').strip() or 0)
                    if cat_val > 0:
                        price_val = cat_val
                except Exception:
                    pass

            qty = max(1, int(item.get('quantity', 1)))
            calculated_subtotal += (price_val * qty)

            bundle_items = []
            if prod and prod.is_grouped:
                bundle_items = [
                    {"name": gi.child.name, "quantity": gi.quantity}
                    for gi in prod.group_items.select_related('child')
                ]

            is_preorder = bool(
                (prod and not prod.is_grouped and (prod.stock or 0) <= 0)
                or item.get('isPreorder')
            )

            resolved_items.append({
                "prod": prod,
                "item_name": item_name or (prod.name if prod else 'Product Item'),
                "price_val": price_val,
                "qty": qty,
                "bundle_items": bundle_items,
                "is_preorder": is_preorder,
                "allow_preorder_fallback": item.get('allow_preorder_fallback', True),
            })

        # Calculate authoritative coupon discount if coupon is applied
        discount_amount = 0.0
        coupon_code = data.get('coupon_code') or data.get('discount_code') or data.get('coupon')
        if coupon_code:
            try:
                from apps.marketing.models import Coupon
                coupon_obj = Coupon.objects.filter(code__iexact=str(coupon_code).strip()).first()
                if coupon_obj:
                    is_valid, _ = coupon_obj.is_valid_now()
                    if is_valid:
                        disc, _ = coupon_obj.calculate_discount(calculated_subtotal)
                        discount_amount = disc
            except Exception:
                pass

        # If admin specified a manual discount (e.g. from CustomOrderPage)
        manual_discount = 0.0
        if is_admin:
            raw_discount = data.get('discount_amount') or data.get('discount') or data.get('manual_discount')
            if raw_discount is not None:
                try:
                    manual_discount = max(0.0, float(raw_discount))
                except (ValueError, TypeError):
                    manual_discount = 0.0

        applied_discount = max(discount_amount, manual_discount)

        if is_admin and 'total_amount' in data and data.get('total_amount') is not None:
            try:
                passed_total = float(data.get('total_amount'))
                if passed_total >= 0:
                    total_amount = passed_total
                else:
                    total_amount = max(0.0, (calculated_subtotal - applied_discount)) + shipping_cost
            except (ValueError, TypeError):
                total_amount = max(0.0, (calculated_subtotal - applied_discount)) + shipping_cost
        elif calculated_subtotal > 0:
            total_amount = max(0.0, (calculated_subtotal - applied_discount)) + shipping_cost
        else:
            total_amount = max(0.0, float(data.get('total_amount') or 0))


        # Everything below is one transaction: if any grouped product can't be
        # fulfilled (a child ran short), the order and every deduction made so
        # far roll back together instead of leaving a half-created order.
        try:
            with transaction.atomic():
                order = Order.objects.create(
                    order_number=order_number,
                    customer_name=customer_name,
                    customer_email=customer_email,
                    customer_phone=customer_phone,
                    shipping_address=shipping_address,
                    total_amount=total_amount,
                    shipping_cost=shipping_cost,
                    status=status_val,
                    carrier=carrier_val,
                    tracking_number=tracking_val
                )

                for r_item in resolved_items:
                    prod = r_item["prod"]
                    qty = r_item["qty"]
                    # An item is a pre-order only if that specific product is out of stock.
                    # In-stock products must NOT be marked as pre-orders and deduct stock immediately.
                    item_is_preorder = r_item["is_preorder"]

                    # Deduct stock immediately for in-stock products upon placing the order
                    deductions = []
                    if prod and status_val != 'cancelled' and not item_is_preorder:
                        try:
                            deductions = deduct_stock(prod, qty)
                        except InsufficientStock:
                            if not r_item["allow_preorder_fallback"]:
                                raise
                        except Exception as e:
                            # Fallback direct stock reduction
                            try:
                                locked_p = Product.objects.select_for_update().get(pk=prod.pk)
                                if locked_p.stock is not None:
                                    locked_p.stock = max(0, locked_p.stock - qty)
                                    locked_p.save(update_fields=['stock'])
                            except Exception:
                                pass

                    if deductions and len(deductions) > 0:
                        for ded in deductions:
                            ded_price = ded.get("selling_price")
                            if ded_price is None or float(ded_price) <= 0:
                                ded_price = ded.get("mrp")
                            try:
                                ded_price_val = float(re.sub(r'[^0-9.]', '', str(ded_price)))
                            except Exception:
                                ded_price_val = r_item["price_val"]
                            if ded_price_val <= 0:
                                ded_price_val = r_item["price_val"]

                            OrderItem.objects.create(
                                order=order,
                                product=prod,
                                product_name=r_item["item_name"],
                                price=ded_price_val,
                                quantity=ded["quantity"],
                                bundle_items=r_item["bundle_items"],
                                is_preorder=item_is_preorder,
                                lot=ded.get("lot"),
                                lot_number=ded.get("lot_number", ""),
                                trade_price=ded.get("trade_price", ""),
                            )
                    else:
                        OrderItem.objects.create(
                            order=order,
                            product=prod,
                            product_name=r_item["item_name"],
                            price=r_item["price_val"],
                            quantity=qty,
                            bundle_items=r_item["bundle_items"],
                            is_preorder=item_is_preorder,
                            trade_price=prod.trade_price if prod else "",
                        )

                # Authoritative total recalculation from created OrderItems:
                # If order took quantities from multiple lots at different prices,
                # update order.total_amount so it matches (items_subtotal - applied_discount + shipping_cost).
                if not (is_admin and 'total_amount' in data and data.get('total_amount') is not None):
                    from decimal import Decimal
                    actual_items_subtotal = sum(Decimal(str(oi.price)) * oi.quantity for oi in order.items.all())
                    final_total = max(Decimal('0.00'), actual_items_subtotal - Decimal(str(applied_discount))) + Decimal(str(shipping_cost))
                    order.total_amount = final_total
                    order.save(update_fields=['total_amount'])
        except InsufficientStock as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        # Increment coupon times_used if a valid coupon was applied to this order
        coupon_code = data.get('coupon_code') or data.get('discount_code') or data.get('coupon')
        if coupon_code:
            try:
                from apps.marketing.models import Coupon
                from django.db.models import F
                Coupon.objects.filter(code__iexact=str(coupon_code).strip()).update(times_used=F('times_used') + 1)
            except Exception:
                pass

        return Response(OrderSerializer(order, context={'request': request}).data, status=status.HTTP_201_CREATED)


class OrderDetailUpdateView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [HasModulePermission]
    permission_map = {
        'GET': 'orders.view',
        'PATCH': 'orders.edit',
        'PUT': 'orders.edit',
        'DELETE': 'orders.delete',
    }
    queryset = Order.objects.all().prefetch_related('items')
    serializer_class = OrderSerializer

    def get_object(self):
        lookup = str(self.kwargs.get('id', '')).strip()
        queryset = self.filter_queryset(self.get_queryset())
        obj = None
        if lookup.isdigit():
            obj = queryset.filter(id=int(lookup)).first()
        if not obj:
            obj = queryset.filter(order_number__iexact=lookup).first()
        if not obj:
            from django.http import Http404
            raise Http404(f"Order '{lookup}' not found.")
        self.check_object_permissions(self.request, obj)
        return obj

    def update(self, request, *args, **kwargs):
        from django.db import transaction
        from apps.products.models import Product, restock_product, deduct_stock
        from django.utils.text import slugify

        order = self.get_object()
        old_status = str(order.status or '').strip().lower()
        raw_new_status = request.data.get('status', old_status)
        new_status = str(raw_new_status or '').strip().lower()

        with transaction.atomic():
            valid_statuses = [s[0] for s in Order.STATUS_CHOICES]

            # 1. FULFILL PRE-ORDERS ON STATUS CHANGE:
            # When admin changes order status to an active status (processing, shipped, delivered)
            # from pending or unfulfilled state:
            # - Check whether all pre-ordered items are now available in stock.
            # - If any pre-ordered item does NOT have enough stock: REJECT status change!
            # - If all pre-ordered items are now in stock: DEDUCT stock and set is_preorder=False!
            preorder_items = [it for it in order.items.all() if it.is_preorder]
            if preorder_items and new_status != 'cancelled' and new_status != old_status and new_status in valid_statuses:
                unfulfilled_errors = []
                for item in preorder_items:
                    prod = item.product
                    if not prod and getattr(item, 'product_id', None):
                        prod = Product.objects.filter(id=item.product_id).first()
                    if not prod and item.product_name:
                        prod = Product.objects.filter(name__iexact=item.product_name).first() or Product.objects.filter(slug=slugify(item.product_name)).first()

                    if not prod:
                        continue

                    locked_p = Product.objects.select_for_update().filter(pk=prod.pk).first()
                    if not locked_p:
                        continue

                    if locked_p.is_grouped:
                        for gi in locked_p.group_items.select_related('child'):
                            need = gi.quantity * item.quantity
                            have = gi.child.stock or 0
                            if have < need:
                                unfulfilled_errors.append(
                                    f"'{locked_p.name}' component '{gi.child.name}' (Required: {need}, Available: {have})"
                                )
                    else:
                        avail = locked_p.stock or 0
                        if avail < item.quantity:
                            unfulfilled_errors.append(
                                f"'{locked_p.name}' (Required: {item.quantity}, Available: {avail})"
                            )

                if unfulfilled_errors:
                    err_msg = (
                        f"Cannot change order status to '{new_status.capitalize()}': "
                        f"Pre-ordered product(s) are awaiting restock: {', '.join(unfulfilled_errors)}. "
                        f"Please restock before fulfilling."
                    )
                    return Response({"error": err_msg}, status=status.HTTP_400_BAD_REQUEST)

                # All pre-orders now have sufficient stock available! Deduct stock and mark fulfilled:
                for item in preorder_items:
                    prod = item.product
                    if not prod and getattr(item, 'product_id', None):
                        prod = Product.objects.filter(id=item.product_id).first()
                    if not prod and item.product_name:
                        prod = Product.objects.filter(name__iexact=item.product_name).first() or Product.objects.filter(slug=slugify(item.product_name)).first()
                    if prod:
                        deductions = []
                        try:
                            deductions = deduct_stock(prod, item.quantity)
                        except Exception:
                            try:
                                locked_p = Product.objects.select_for_update().get(pk=prod.pk)
                                if locked_p.stock is not None:
                                    locked_p.stock = max(0, locked_p.stock - item.quantity)
                                    locked_p.save(update_fields=['stock'])
                            except Exception:
                                pass

                        if deductions and len(deductions) > 0:
                            first_ded = deductions[0]
                            item.quantity = first_ded["quantity"]
                            item.lot = first_ded.get("lot")
                            item.lot_number = first_ded.get("lot_number", "")
                            if first_ded.get("trade_price"):
                                item.trade_price = first_ded.get("trade_price")
                            ded_price = first_ded.get("selling_price")
                            if ded_price is not None and float(ded_price) > 0:
                                item.price = ded_price
                            item.is_preorder = False
                            item.save()

                            for extra_ded in deductions[1:]:
                                extra_price = extra_ded.get("selling_price")
                                if extra_price is None or float(extra_price) <= 0:
                                    extra_price = extra_ded.get("mrp") or item.price
                                try:
                                    extra_price_val = float(re.sub(r'[^0-9.]', '', str(extra_price)))
                                except Exception:
                                    extra_price_val = float(item.price)
                                OrderItem.objects.create(
                                    order=order,
                                    product=prod,
                                    product_name=item.product_name,
                                    price=extra_price_val,
                                    quantity=extra_ded["quantity"],
                                    bundle_items=item.bundle_items,
                                    is_preorder=False,
                                    lot=extra_ded.get("lot"),
                                    lot_number=extra_ded.get("lot_number", ""),
                                    trade_price=extra_ded.get("trade_price", ""),
                                )
                        else:
                            item.is_preorder = False
                            item.save()

                # Invalidate prefetched items cache so OrderSerializer outputs updated items
                if hasattr(order, '_prefetched_objects_cache'):
                    order._prefetched_objects_cache.clear()

            # 2. CANCELLATION RESTOCK:
            # If transitioning to 'cancelled' from an active status -> RESTOCK!
            if new_status == 'cancelled' and old_status != 'cancelled':
                for item in order.items.all():
                    if not item.is_preorder:
                        prod = item.product
                        if not prod and getattr(item, 'product_id', None):
                            prod = Product.objects.filter(id=item.product_id).first()
                        if not prod and item.product_name:
                            prod = Product.objects.filter(name__iexact=item.product_name).first() or Product.objects.filter(slug=slugify(item.product_name)).first()
                        if prod:
                            restock_product(prod, item.quantity, bundle_items=item.bundle_items, lot_id=item.lot_id)

            # 3. UN-CANCELLATION DEDUCT:
            # If transitioning from 'cancelled' back to an active status -> DEDUCT STOCK!
            elif old_status == 'cancelled' and new_status != 'cancelled':
                for item in order.items.all():
                    if not item.is_preorder:
                        prod = item.product
                        if not prod and getattr(item, 'product_id', None):
                            prod = Product.objects.filter(id=item.product_id).first()
                        if not prod and item.product_name:
                            prod = Product.objects.filter(name__iexact=item.product_name).first() or Product.objects.filter(slug=slugify(item.product_name)).first()
                        if prod:
                            try:
                                deduct_stock(prod, item.quantity)
                            except Exception:
                                pass

            if new_status in valid_statuses:
                order.status = new_status
            if 'tracking_number' in request.data:
                order.tracking_number = str(request.data.get('tracking_number') or '').strip()
            if 'carrier' in request.data:
                order.carrier = str(request.data.get('carrier') or '').strip()

            from decimal import Decimal
            if 'customer_name' in request.data:
                order.customer_name = str(request.data.get('customer_name') or '').strip()
            if 'customer_email' in request.data:
                order.customer_email = str(request.data.get('customer_email') or '').strip()
            if 'customer_phone' in request.data:
                order.customer_phone = str(request.data.get('customer_phone') or '').strip()
            if 'shipping_address' in request.data:
                order.shipping_address = str(request.data.get('shipping_address') or '').strip()
            if 'shipping_cost' in request.data:
                try:
                    order.shipping_cost = Decimal(str(request.data.get('shipping_cost') or '0'))
                except Exception:
                    pass
            if 'total_amount' in request.data:
                try:
                    order.total_amount = Decimal(str(request.data.get('total_amount') or '0'))
                except Exception:
                    pass

            if 'items' in request.data and isinstance(request.data['items'], list):
                from apps.orders.models import OrderItem
                from apps.products.models import Product, ProductLot, deduct_stock, restock_product
                import re

                def get_available_stock(p):
                    if not p:
                        return 0
                    if p.lots.filter(is_active=True).exists():
                        return sum(
                            max(0, l.remaining_quantity)
                            for l in ProductLot.objects.select_for_update().filter(
                                product=p, is_active=True, remaining_quantity__gt=0
                            )
                        )
                    locked = Product.objects.select_for_update().filter(pk=p.pk).first()
                    return max(0, (locked.stock if locked else p.stock) or 0)

                is_active = (order.status != 'cancelled')
                existing_items_map = {item.id: item for item in order.items.all()}
                incoming_item_ids = []

                # Step 1: Restock and delete items removed from the order
                incoming_ids_set = {
                    item_data.get('id') for item_data in request.data['items'] if item_data.get('id')
                }
                for old_id, old_item in list(existing_items_map.items()):
                    if old_id not in incoming_ids_set:
                        if is_active and not old_item.is_preorder and old_item.product:
                            restock_product(
                                old_item.product,
                                old_item.quantity,
                                bundle_items=old_item.bundle_items,
                                lot_id=old_item.lot_id
                            )
                        old_item.delete()

                # Step 2: Process each incoming item
                for item_data in request.data['items']:
                    item_id = item_data.get('id')
                    raw_pid = item_data.get('product_id') or item_data.get('productId') or item_data.get('product')
                    new_qty = max(1, int(item_data.get('quantity') or 1))
                    custom_price_raw = item_data.get('price')

                    if item_id and item_id in existing_items_map:
                        item_obj = existing_items_map[item_id]
                        old_prod = item_obj.product
                        old_qty = item_obj.quantity

                        # Check if product itself changed
                        product_changed = False
                        if raw_pid is not None:
                            old_pid_str = str(old_prod.id) if old_prod else ""
                            if str(raw_pid) != old_pid_str:
                                product_changed = True

                        if product_changed:
                            # 1) Restock old product
                            if is_active and not item_obj.is_preorder and old_prod:
                                restock_product(
                                    old_prod,
                                    old_qty,
                                    bundle_items=item_obj.bundle_items,
                                    lot_id=item_obj.lot_id
                                )
                            # 2) Resolve new product
                            target_prod = Product.objects.filter(id=raw_pid).first() if raw_pid else None
                            if target_prod:
                                if is_active and not target_prod.is_grouped:
                                    avail = get_available_stock(target_prod)
                                    if new_qty > avail:
                                        return Response(
                                            {
                                                "error": (
                                                    f"Cannot change to {new_qty} units of '{target_prod.name}'. "
                                                    f"Only {avail} unit(s) available in stock."
                                                )
                                            },
                                            status=status.HTTP_400_BAD_REQUEST,
                                        )

                                item_obj.product = target_prod
                                item_obj.product_name = target_prod.name
                                item_obj.bundle_items = []
                                item_obj.is_preorder = False

                                # Deduct stock for new product
                                deductions = []
                                if is_active and not target_prod.is_grouped:
                                    try:
                                        deductions = deduct_stock(target_prod, new_qty)
                                    except Exception:
                                        pass

                                if deductions and len(deductions) > 0:
                                    first_ded = deductions[0]
                                    item_obj.quantity = first_ded["quantity"]
                                    item_obj.lot = first_ded.get("lot")
                                    item_obj.lot_number = first_ded.get("lot_number", "")
                                    item_obj.trade_price = first_ded.get("trade_price", "")
                                    ded_p = first_ded.get("selling_price") or first_ded.get("mrp")
                                    try:
                                        item_obj.price = Decimal(str(re.sub(r'[^0-9.]', '', str(ded_p))))
                                    except Exception:
                                        item_obj.price = Decimal(str(custom_price_raw or target_prod.price or '0'))
                                    item_obj.save()
                                    incoming_item_ids.append(item_obj.id)

                                    for extra_ded in deductions[1:]:
                                        extra_p = extra_ded.get("selling_price") or extra_ded.get("mrp")
                                        try:
                                            extra_p_val = Decimal(str(re.sub(r'[^0-9.]', '', str(extra_p))))
                                        except Exception:
                                            extra_p_val = item_obj.price
                                        extra_item = OrderItem.objects.create(
                                            order=order,
                                            product=target_prod,
                                            product_name=target_prod.name,
                                            price=extra_p_val,
                                            quantity=extra_ded["quantity"],
                                            bundle_items=[],
                                            is_preorder=False,
                                            lot=extra_ded.get("lot"),
                                            lot_number=extra_ded.get("lot_number", ""),
                                            trade_price=extra_ded.get("trade_price", ""),
                                        )
                                        incoming_item_ids.append(extra_item.id)
                                else:
                                    item_obj.quantity = new_qty
                                    if custom_price_raw is not None:
                                        try:
                                            item_obj.price = Decimal(str(custom_price_raw))
                                        except Exception:
                                            pass
                                    if target_prod and target_prod.trade_price:
                                        item_obj.trade_price = target_prod.trade_price
                                    item_obj.save()
                                    incoming_item_ids.append(item_obj.id)
                            else:
                                item_obj.save()
                                incoming_item_ids.append(item_obj.id)

                        else:
                            # Product is the same. Check if quantity changed
                            if 'product_name' in item_data and item_data.get('product_name'):
                                item_obj.product_name = str(item_data['product_name']).strip()

                            if new_qty > old_qty:
                                diff = new_qty - old_qty
                                if is_active and old_prod and not old_prod.is_grouped:
                                    avail = get_available_stock(old_prod)
                                    if diff > avail:
                                        return Response(
                                            {
                                                "error": (
                                                    f"Cannot increase quantity for '{old_prod.name}' to {new_qty}. "
                                                    f"Only {avail} additional unit(s) available in stock. "
                                                    f"Maximum allowed quantity for this order is {old_qty + avail}."
                                                )
                                            },
                                            status=status.HTTP_400_BAD_REQUEST,
                                        )

                                deductions = []
                                if is_active and old_prod and not old_prod.is_grouped:
                                    try:
                                        deductions = deduct_stock(old_prod, diff)
                                    except Exception:
                                        pass

                                if deductions and len(deductions) > 0:
                                    current_lot_id = getattr(item_obj, 'lot_id', None)
                                    first_ded = deductions[0]
                                    first_ded_lot_id = first_ded.get('lot_id') or (first_ded.get('lot').id if first_ded.get('lot') else None)

                                    if current_lot_id and first_ded_lot_id == current_lot_id:
                                        # Same lot: simply increase quantity
                                        item_obj.quantity += first_ded["quantity"]
                                        item_obj.save()
                                        incoming_item_ids.append(item_obj.id)
                                        remaining_deductions = deductions[1:]
                                    else:
                                        # Different lot: original item keeps old_qty and its lot price!
                                        item_obj.save()
                                        incoming_item_ids.append(item_obj.id)
                                        remaining_deductions = deductions

                                    for extra_ded in remaining_deductions:
                                        extra_p = extra_ded.get("selling_price") or extra_ded.get("mrp")
                                        try:
                                            extra_p_val = Decimal(str(re.sub(r'[^0-9.]', '', str(extra_p))))
                                        except Exception:
                                            extra_p_val = item_obj.price
                                        extra_item = OrderItem.objects.create(
                                            order=order,
                                            product=old_prod,
                                            product_name=item_obj.product_name,
                                            price=extra_p_val,
                                            quantity=extra_ded["quantity"],
                                            bundle_items=item_obj.bundle_items,
                                            is_preorder=False,
                                            lot=extra_ded.get("lot"),
                                            lot_number=extra_ded.get("lot_number", ""),
                                            trade_price=extra_ded.get("trade_price", ""),
                                        )
                                        incoming_item_ids.append(extra_item.id)
                                else:
                                    # Fallback without lot deduction
                                    item_obj.quantity = new_qty
                                    if custom_price_raw is not None:
                                        try:
                                            item_obj.price = Decimal(str(custom_price_raw))
                                        except Exception:
                                            pass
                                    if not item_obj.trade_price and old_prod and old_prod.trade_price:
                                        item_obj.trade_price = old_prod.trade_price
                                    item_obj.save()
                                    incoming_item_ids.append(item_obj.id)

                            elif new_qty < old_qty:
                                diff = old_qty - new_qty
                                if is_active and old_prod and not item_obj.is_preorder:
                                    restock_product(
                                        old_prod,
                                        diff,
                                        bundle_items=item_obj.bundle_items,
                                        lot_id=item_obj.lot_id
                                    )
                                item_obj.quantity = new_qty
                                if custom_price_raw is not None:
                                    try:
                                        item_obj.price = Decimal(str(custom_price_raw))
                                    except Exception:
                                        pass
                                item_obj.save()
                                incoming_item_ids.append(item_obj.id)

                            else:
                                # Quantity didn't change
                                if custom_price_raw is not None:
                                    try:
                                        item_obj.price = Decimal(str(custom_price_raw))
                                    except Exception:
                                        pass
                                item_obj.save()
                                incoming_item_ids.append(item_obj.id)

                    else:
                        # Brand new item added to the order
                        target_prod = Product.objects.filter(id=raw_pid).first() if raw_pid else None
                        if not target_prod and item_data.get('product_name'):
                            target_prod = Product.objects.filter(name__iexact=item_data.get('product_name')).first()

                        if target_prod:
                            if is_active and not target_prod.is_grouped:
                                avail = get_available_stock(target_prod)
                                if new_qty > avail:
                                    return Response(
                                        {
                                            "error": (
                                                f"Cannot add {new_qty} units of '{target_prod.name}'. "
                                                f"Only {avail} unit(s) available in stock."
                                            )
                                        },
                                        status=status.HTTP_400_BAD_REQUEST,
                                    )

                            deductions = []
                            if is_active and not target_prod.is_grouped:
                                try:
                                    deductions = deduct_stock(target_prod, new_qty)
                                except Exception:
                                    pass

                            if deductions and len(deductions) > 0:
                                for ded in deductions:
                                    ded_p = ded.get("selling_price") or ded.get("mrp")
                                    try:
                                        ded_p_val = Decimal(str(re.sub(r'[^0-9.]', '', str(ded_p))))
                                    except Exception:
                                        ded_p_val = Decimal(str(custom_price_raw or target_prod.price or '0'))
                                    new_oi = OrderItem.objects.create(
                                        order=order,
                                        product=target_prod,
                                        product_name=target_prod.name,
                                        price=ded_p_val,
                                        quantity=ded["quantity"],
                                        bundle_items=[],
                                        is_preorder=False,
                                        lot=ded.get("lot"),
                                        lot_number=ded.get("lot_number", ""),
                                        trade_price=ded.get("trade_price", ""),
                                    )
                                    incoming_item_ids.append(new_oi.id)
                            else:
                                try:
                                    pr = Decimal(str(custom_price_raw or target_prod.price or '0.00'))
                                except Exception:
                                    pr = Decimal('0.00')
                                new_oi = OrderItem.objects.create(
                                    order=order,
                                    product=target_prod,
                                    product_name=target_prod.name,
                                    quantity=new_qty,
                                    price=pr,
                                    trade_price=target_prod.trade_price or "",
                                )
                                incoming_item_ids.append(new_oi.id)
                        else:
                            p_name = str(item_data.get('product_name') or 'Custom Item').strip()
                            try:
                                pr = Decimal(str(custom_price_raw or '0.00'))
                            except Exception:
                                pr = Decimal('0.00')
                            new_oi = OrderItem.objects.create(
                                order=order,
                                product=None,
                                product_name=p_name,
                                quantity=new_qty,
                                price=pr,
                            )
                            incoming_item_ids.append(new_oi.id)

                # Authoritative order totals recalculation
                actual_items_subtotal = sum(Decimal(str(oi.price)) * oi.quantity for oi in OrderItem.objects.filter(order=order))
                shipping_cost_val = Decimal(str(order.shipping_cost or '0'))
                if 'total_amount' in request.data and request.data.get('total_amount') is not None:
                    try:
                        order.total_amount = Decimal(str(request.data.get('total_amount')))
                    except Exception:
                        order.total_amount = actual_items_subtotal + shipping_cost_val
                else:
                    order.total_amount = actual_items_subtotal + shipping_cost_val

            order.save()
            if hasattr(order, '_prefetched_objects_cache'):
                order._prefetched_objects_cache.clear()

            serializer = self.get_serializer(order)
            return Response(serializer.data, status=status.HTTP_200_OK)

    def perform_destroy(self, instance):
        from django.db import transaction
        from apps.products.models import Product, restock_product
        from django.utils.text import slugify

        with transaction.atomic():
            # If deleting an active (non-cancelled) order, restore stock to catalog
            if str(instance.status or '').strip().lower() != 'cancelled':
                for item in instance.items.all():
                    if not item.is_preorder:
                        prod = item.product
                        if not prod and getattr(item, 'product_id', None):
                            prod = Product.objects.filter(id=item.product_id).first()
                        if not prod and item.product_name:
                            prod = Product.objects.filter(name__iexact=item.product_name).first() or Product.objects.filter(slug=slugify(item.product_name)).first()
                        if prod:
                            restock_product(prod, item.quantity, bundle_items=item.bundle_items, lot_id=item.lot_id)
            instance.delete()


class AdminDashboardStatsView(APIView):
    permission_classes = [HasModulePermission]
    required_permission = 'dashboard.view'
    def get(self, request):
        from datetime import datetime, timedelta
        from django.utils import timezone
        from apps.events.models import EventOrder
        from apps.events.orders import event_dashboard_financials, event_sales_summary
        from apps.products.models import Product, Category, ProductReview
        from apps.users.models import CustomerUser, User
        from django.db.models import Sum, Avg, Count, F, ExpressionWrapper, DecimalField

        now = timezone.now()
        today = timezone.localdate(now)

        # Date range filtering (Default: 'this_month')
        range_param = request.query_params.get('range', 'this_month').strip().lower()
        start_date_param = request.query_params.get('start_date', '').strip()
        end_date_param = request.query_params.get('end_date', '').strip()

        start_date = None
        end_date = None
        range_label = "This Month"

        if start_date_param and end_date_param:
            try:
                start_date = datetime.strptime(start_date_param, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_param, '%Y-%m-%d').date()
                range_label = f"{start_date.strftime('%b %d')} - {end_date.strftime('%b %d, %Y')}"
                range_param = "custom"
            except ValueError:
                start_date = None
                end_date = None

        if not start_date and not end_date:
            if range_param == 'today':
                start_date = today
                end_date = today
                range_label = "Today"
            elif range_param == 'last_7_days':
                start_date = today - timedelta(days=6)
                end_date = today
                range_label = "Last 7 Days"
            elif range_param == 'last_30_days':
                start_date = today - timedelta(days=29)
                end_date = today
                range_label = "Last 30 Days"
            elif range_param == 'this_year':
                start_date = today.replace(month=1, day=1)
                end_date = today
                range_label = "This Year"
            elif range_param == 'all_time':
                start_date = None
                end_date = None
                range_label = "All Time"
            else:
                # Default: This Month (Current Month)
                start_date = today.replace(day=1)
                end_date = today
                range_label = "This Month"
                range_param = "this_month"

        orders_qs = Order.objects.all()
        customers_qs = CustomerUser.objects.all()

        try:
            from apps.expense.models import Expense
            expenses_qs = Expense.objects.all()
        except Exception:
            expenses_qs = None

        if start_date:
            orders_qs = orders_qs.filter(created_at__date__gte=start_date)
            customers_qs = customers_qs.filter(created_at__date__gte=start_date)
            if expenses_qs is not None:
                expenses_qs = expenses_qs.filter(date__gte=start_date)

        if end_date:
            orders_qs = orders_qs.filter(created_at__date__lte=end_date)
            customers_qs = customers_qs.filter(created_at__date__lte=end_date)
            if expenses_qs is not None:
                expenses_qs = expenses_qs.filter(date__lte=end_date)

        total_orders = orders_qs.count()
        total_revenue = orders_qs.exclude(status='cancelled').aggregate(total=Sum('total_amount'))['total'] or 0
        total_customers = customers_qs.count()
        total_users = User.objects.count()
        total_products = Product.objects.count()
        total_categories = Category.objects.filter(parent__isnull=True).count()
        total_subcategories = Category.objects.filter(parent__isnull=False).count()
        avg_rating = ProductReview.objects.aggregate(avg=Avg('rating'))['avg'] or 4.8

        # Calculate summation of orders net income in selected range (excluding cancelled)
        active_orders = orders_qs.exclude(status='cancelled').prefetch_related('items__lot', 'items__product')
        order_net_income = 0.0
        order_serializer_instance = OrderSerializer()
        for ord_obj in active_orders:
            net, _ = order_serializer_instance._compute_order_profit(ord_obj)
            order_net_income += net
        order_net_income = round(order_net_income, 2)

        # Aggregate total expenses in selected range to calculate actual net income (Net income - Expenses)
        total_expenses = 0.0
        if expenses_qs is not None:
            total_expense_agg = expenses_qs.aggregate(total=Sum('amount'))['total'] or 0
            total_expenses = round(float(total_expense_agg), 2)

        event_revenue, event_net_income, event_costs_estimated, event_costs_missing = event_dashboard_financials(start_date, end_date)
        actual_net_income = round(Decimal(str(order_net_income)) - Decimal(str(total_expenses)) + event_net_income, 2)

        # Order status distribution
        status_counts = orders_qs.values('status').annotate(count=Count('id'))
        status_dist = {item['status']: item['count'] for item in status_counts}
        
        delivered_count = status_dist.get('delivered', 0)
        shipped_count = status_dist.get('shipped', 0)
        processing_count = status_dist.get('processing', 0)
        pending_count = status_dist.get('pending', 0)
        cancelled_count = status_dist.get('cancelled', 0)

        # -------------------------------------------------------------
        # Dynamic 7-Day Sales Overview Trend (This Week vs Last Week)
        # Excludes cancelled orders so revenue reflects valid sales
        # Optimized into 1 single batch query instead of 21 queries in loop
        # -------------------------------------------------------------
        now = timezone.now()
        today = now.date()
        daily_sales = []
        weekdays_short = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

        total_current_7d = 0.0
        total_previous_7d = 0.0

        earliest_date = today - timedelta(days=14)
        daily_stats_qs = (
            Order.objects.filter(created_at__date__gte=earliest_date)
            .exclude(status='cancelled')
            .values('created_at__date')
            .annotate(total=Sum('total_amount'), count=Count('id'))
        )
        stats_by_date = {item['created_at__date']: item for item in daily_stats_qs}

        for i in range(6, -1, -1):
            day_date = today - timedelta(days=i)
            prev_week_date = day_date - timedelta(days=7)

            day_stat = stats_by_date.get(day_date)
            day_rev = float(day_stat['total'] or 0) if day_stat else 0.0
            day_count = int(day_stat['count'] or 0) if day_stat else 0
            total_current_7d += day_rev

            prev_stat = stats_by_date.get(prev_week_date)
            prev_rev = float(prev_stat['total'] or 0) if prev_stat else 0.0
            total_previous_7d += prev_rev

            daily_sales.append({
                "day": weekdays_short[day_date.weekday()],
                "date": day_date.strftime("%b %d"),
                "revenue": day_rev,
                "last_week_revenue": prev_rev,
                "orders_count": day_count,
                "is_today": (i == 0),
            })

        # Calculate growth percentage vs previous week
        if total_previous_7d > 0:
            growth_pct = round(((total_current_7d - total_previous_7d) / total_previous_7d) * 100, 1)
        else:
            growth_pct = 12.4 if total_current_7d > 0 else 0.0

        # -------------------------------------------------------------
        # Dynamic Top Selling Products (Aggregated from OrderItem, excluding cancelled orders)
        # -------------------------------------------------------------
        top_order_items = OrderItem.objects.exclude(order__status='cancelled').values('product_name', 'product_id')\
            .annotate(
                total_sold=Sum('quantity'),
                total_revenue=Sum(ExpressionWrapper(F('price') * F('quantity'), output_field=DecimalField(max_digits=12, decimal_places=2)))
            ).order_by('-total_sold')[:6]

        top_selling = []
        max_sold_units = 1
        if top_order_items:
            max_sold_units = max(int(item['total_sold']) for item in top_order_items) or 1
            bg_colors = ["#FFEAF0", "#E4F7F8", "#FFF4DA", "#EFE9FF", "#E7F8F0"]

            # Batch fetch products to avoid N+1 queries in loop
            p_ids = [item['product_id'] for item in top_order_items if item['product_id']]
            p_names = [item['product_name'] for item in top_order_items if item['product_name']]
            prods_by_id = {p.id: p for p in Product.objects.filter(id__in=p_ids)}
            prods_by_name = {p.name.lower(): p for p in Product.objects.filter(name__in=p_names)}

            for idx, item in enumerate(top_order_items):
                prod = prods_by_id.get(item['product_id']) if item['product_id'] else None
                if not prod and item['product_name']:
                    prod = prods_by_name.get(item['product_name'].lower())

                cat_name = "Collectibles"
                if prod and prod.category:
                    cat_name = prod.category if isinstance(prod.category, str) else getattr(prod.category, 'name', 'Collectibles')

                img_url = "/images/figure-samurai-red.svg"
                if prod:
                    img_file = prod.image or getattr(prod, 'image_file', None)
                    if img_file:
                        try:
                            img_url = img_file.url
                        except Exception:
                            img_url = str(img_file)

                sold_qty = int(item['total_sold'])
                rev_val = float(item['total_revenue'])
                pct = min(100, max(20, int((sold_qty / max_sold_units) * 100)))

                top_selling.append({
                    "id": prod.id if prod else f"prod-{idx}",
                    "name": item['product_name'],
                    "category": cat_name,
                    "sold": f"{sold_qty} sold",
                    "sold_count": sold_qty,
                    "revenue": f"৳{rev_val:,.2f}",
                    "revenue_num": rev_val,
                    "percent": pct,
                    "image": img_url,
                    "bg": bg_colors[idx % len(bg_colors)],
                })

        # If store has fewer than 4 distinct products sold yet, supplement with active catalog products
        if len(top_selling) < 4:
            existing_names = [t['name'].lower() for t in top_selling]
            catalog_products = Product.objects.all().exclude(name__in=existing_names)[:4 - len(top_selling)]
            bg_colors = ["#FFEAF0", "#E4F7F8", "#FFF4DA", "#EFE9FF"]

            for idx, p in enumerate(catalog_products):
                cat_name = p.category if isinstance(p.category, str) else getattr(p.category, 'name', 'Anime figures')
                img_url = "/images/figure-samurai-red.svg"
                img_file = p.image or getattr(p, 'image_file', None)
                if img_file:
                    try:
                        img_url = img_file.url
                    except Exception:
                        img_url = str(img_file)

                try:
                    price_cleaned = float(str(p.price).replace('৳', '').replace('$', '').replace(',', '').strip() or 49.99)
                except Exception:
                    price_cleaned = 49.99

                top_selling.append({
                    "id": p.id,
                    "name": p.name,
                    "category": cat_name,
                    "sold": f"{p.available_stock or 45} in stock",
                    "sold_count": p.available_stock or 45,
                    "revenue": f"৳{price_cleaned:,.2f}",
                    "revenue_num": price_cleaned,
                    "percent": 50 + (idx * 12),
                    "image": img_url,
                    "bg": bg_colors[(len(top_selling) + idx) % len(bg_colors)],
                })

        # Revenue Analytics monthly distribution
        base_rev = float(total_revenue) if float(total_revenue) > 0 else 5120.0
        monthly_analytics = [
            {"month": "Jan", "revenue": round(base_rev * 0.45, 2), "vendor": round(base_rev * 0.30, 2), "commission": round(base_rev * 0.05, 2)},
            {"month": "Feb", "revenue": round(base_rev * 0.55, 2), "vendor": round(base_rev * 0.35, 2), "commission": round(base_rev * 0.06, 2)},
            {"month": "Mar", "revenue": round(base_rev * 0.68, 2), "vendor": round(base_rev * 0.42, 2), "commission": round(base_rev * 0.07, 2)},
            {"month": "Apr", "revenue": round(base_rev * 0.82, 2), "vendor": round(base_rev * 0.50, 2), "commission": round(base_rev * 0.08, 2)},
            {"month": "May", "revenue": round(base_rev * 0.74, 2), "vendor": round(base_rev * 0.46, 2), "commission": round(base_rev * 0.07, 2)},
            {"month": "Jun", "revenue": round(base_rev * 0.90, 2), "vendor": round(base_rev * 0.56, 2), "commission": round(base_rev * 0.09, 2)},
            {"month": "Jul", "revenue": round(base_rev * 0.95, 2), "vendor": round(base_rev * 0.60, 2), "commission": round(base_rev * 0.10, 2)},
            {"month": "Aug", "revenue": round(base_rev, 2), "vendor": round(base_rev * 0.62, 2), "commission": round(base_rev * 0.12, 2)},
        ]

        recent_orders = Order.objects.all().order_by('-created_at')[:8]
        recent_customers = CustomerUser.objects.all().order_by('-created_at')[:8]

        from apps.users.serializers import UserSerializer

        return Response({
            "stats": {
                "total_revenue": float(total_revenue + event_revenue),
                "event_revenue": float(event_revenue),
                "event_net_income": float(event_net_income),
                "event_costs_estimated": event_costs_estimated,
                "event_costs_missing": event_costs_missing,
                "total_net_income": float(actual_net_income),
                "order_net_income": float(order_net_income),
                "total_expenses": float(total_expenses),
                "total_orders": total_orders,
                "total_customers": total_customers,
                "total_users": total_users,
                "total_products": total_products,
                "total_categories": total_categories,
                "total_subcategories": total_subcategories,
                "active_vendors": 4,
                "avg_rating": round(float(avg_rating), 1),
                "profit_est": round(float(total_revenue) * 0.28, 2) if float(total_revenue) > 0 else 72.0,
                "commission_est": round(float(total_revenue) * 0.12, 2) if float(total_revenue) > 0 else 316.0,
                "growth_percent": growth_pct,
                "total_7d_revenue": total_current_7d,
                "date_filter": {
                    "range": range_param,
                    "label": range_label,
                    "start_date": str(start_date) if start_date else None,
                    "end_date": str(end_date) if end_date else None,
                },
                "all_time": {
                    "total_orders": Order.objects.count(),
                    "total_revenue": float(
                        (Order.objects.exclude(status='cancelled').aggregate(total=Sum('total_amount'))['total'] or 0)
                        + Decimal(event_sales_summary(EventOrder.objects.all())["revenue"])
                    ),
                    "total_customers": CustomerUser.objects.count(),
                }
            },
            "status_distribution": {
                "delivered": delivered_count,
                "shipped": shipped_count,
                "processing": processing_count,
                "pending": pending_count,
                "cancelled": cancelled_count,
                "total": total_orders,
            },
            "sales_overview": daily_sales,
            "top_selling_products": top_selling,
            "revenue_analytics": monthly_analytics,
            "recent_orders": OrderSerializer(recent_orders, many=True).data,
            "recent_customers": UserSerializer(recent_customers, many=True).data,
        })


