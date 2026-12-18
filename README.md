# Make My Hamper

An online gift-hamper store built with Django: shop curated hampers by occasion, event and recipient,
or build your own hamper step by step.

## Features
- Catalogue with filters, search, wishlist and reviews from verified buyers
- Build Your Hamper: pick a basket, gifts and decorations
- Cart, guest checkout, Cash on Delivery and Razorpay online payments
- Coupons (percentage, flat or free delivery; personal, first-order and usage limits)
- Email sign-in codes (OTP), order emails and order tracking
- Siya, an AI gift assistant (Google Gemini)
- Light / dark theme
- Custom admin dashboard with analytics, invoices and quick order actions

## Run locally
```
pip install -r requirements.txt
copy .env.example .env      # then fill in your own values (set DJANGO_DEBUG=True locally)
python manage.py migrate
python manage.py runserver
```

## Deploy (Vercel)
The live site uses Vercel + Neon Postgres (`DATABASE_URL`) + Cloudinary for uploaded images
(`CLOUDINARY_URL`). Add the variables from `.env.example` in the Vercel project settings.

## Tests
```
python manage.py test myapp
```
