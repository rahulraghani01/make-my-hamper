# Make My Hampers transformation, step 1:
# drop the embroidery catalogue (Category, Product, ProductImage, ProductInquiryTable,
# FeedbackTable, Wishlist). Customers (User) are preserved. The hamper catalogue
# is recreated in 0013. A copy of the pre-transformation database is kept in
# db.backup-before-hampers.sqlite3.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('myapp', '0011_user_image'),
    ]

    operations = [
        migrations.DeleteModel(name='Wishlist'),
        migrations.DeleteModel(name='ProductInquiryTable'),
        migrations.DeleteModel(name='FeedbackTable'),
        migrations.DeleteModel(name='ProductImage'),
        migrations.DeleteModel(name='Product'),
        migrations.DeleteModel(name='Category'),
    ]
