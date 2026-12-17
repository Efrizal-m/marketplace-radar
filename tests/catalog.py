"""Katalog produk tiruan (data karangan, bukan produk asli) untuk test & fixture."""
from fakeapp import FakeProduct

SHOPEE_PRODUCTS = [
    FakeProduct("Rak Bumbu Dapur Putar 360 Derajat 2 Susun Anti Karat", "89.000", "37 terjual", "4.9", discount="-15%"),
    FakeProduct("Spatula Silikon Tahan Panas Set 5 Pcs Food Grade", "45.500", "1,2RB terjual", "4.8"),
    FakeProduct("Wadah Bumbu Kaca Magnetik Tempel Kulkas Isi 6", "120.000", "250 terjual", "5.0",
                location="KAB. BANDUNG"),
    FakeProduct("Talenan Kayu Jati Premium Ukuran Besar 40x28cm", "75.000", "10RB+ terjual", "4.9"),
    FakeProduct("Saringan Minyak Stainless Steel Lipat Praktis", "29.900", "88 terjual", "4.7"),
    FakeProduct("Pisau Dapur Jepang Santoku 7 Inch Gagang Kayu", "135.000", "5 terjual", None),
    FakeProduct("Toples Kedap Udara 1.5 Liter Transparan Set 3", "64.000", "512 terjual", "4.8"),
    FakeProduct("Celemek Masak Anti Air Motif Kotak Unisex", "39.000", None, None),
    FakeProduct("Gantungan Panci Dinding Tanpa Bor Isi 10 Pcs", "18.500", "2,4RB terjual", "4.9"),
]
