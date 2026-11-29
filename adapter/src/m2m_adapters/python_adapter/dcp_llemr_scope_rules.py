"""Reviewed finite initialization source rules; exact bytes, never executable imports.

App ready hooks attach checks or data signals. Admin autodiscovery registers
ModelAdmin instances, not ORM classes. UsersConfig imports an absent optional
signal module. The sole model-generation hook is HistoricalRecords, interpreted
separately from its class_prepared source. These rules apply only to bound bytes.
"""

SCOPE_SOURCES = {
    "django/contrib/auth/__init__.py": {
        "distribution": "Django",
        "sha256": "aca7bc664232e817627eeb4fc70eb8430d913cd60fad45fbb78e3dd6604a4b8d",
        "role": "APP_IMPORT",
    },
    "django/contrib/auth/apps.py": {
        "distribution": "Django",
        "sha256": "0e035995ca77935434adec6d8cc344b5a6e2609a2fc582ec7aa6a6c4572fb7f9",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "django/contrib/auth/admin.py": {
        "distribution": "Django",
        "sha256": "61b56da0d6164a4a0b58a78f789d0f97abbac2b85aa31792f1d4ddde7ee15f0b",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "django/contrib/contenttypes/__init__.py": {
        "distribution": "Django",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "django/contrib/contenttypes/apps.py": {
        "distribution": "Django",
        "sha256": "b9e097b74c39042a3c5183fb715d3a9156fff280fdd20dcf2e9ff8d8cd4d6d23",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "django/contrib/contenttypes/admin.py": {
        "distribution": "Django",
        "sha256": "7ca268c4a3ba06d29b47f2223116d4fde26219649e743630c8236084020353ce",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "django/contrib/sessions/__init__.py": {
        "distribution": "Django",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "django/contrib/sessions/apps.py": {
        "distribution": "Django",
        "sha256": "abf7e4a7b6bbff5193d785c790780d2044f4b08b607c17854fb075dfbfca7993",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "django/contrib/sites/__init__.py": {
        "distribution": "Django",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "django/contrib/sites/apps.py": {
        "distribution": "Django",
        "sha256": "7dda3872c6f7353e2ab7f02108669899b9112d2645ab3b4a3d71e74a11a48236",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "django/contrib/sites/admin.py": {
        "distribution": "Django",
        "sha256": "0a5cc2467e1f50f58ed5d36511610f8d20c89e72bced76cd46669dbe362cd60a",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "django/contrib/messages/__init__.py": {
        "distribution": "Django",
        "sha256": "ea6c9023020581cdd20321f93f5b28223c042d111581bc60c4ff397c97207b4e",
        "role": "APP_IMPORT",
    },
    "django/contrib/messages/apps.py": {
        "distribution": "Django",
        "sha256": "c865c129f579585fc495c3db5f8c098d7aba8f3a77f6db673bbb29f0dfc8cce4",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "django/contrib/staticfiles/__init__.py": {
        "distribution": "Django",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "django/contrib/staticfiles/apps.py": {
        "distribution": "Django",
        "sha256": "e3af36bc0e56817849f0380e1509864c1070ddbfb1b188e45759fe4d521cdb9a",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "django/contrib/admin/__init__.py": {
        "distribution": "Django",
        "sha256": "5c09e1af3f393ecc09c79a95a24ea52ef464350bdd50f137f5411e416977b49b",
        "role": "APP_IMPORT",
    },
    "django/contrib/admin/apps.py": {
        "distribution": "Django",
        "sha256": "4600209e9489a6ba12d02fb7103e5016e39127d302706c591edd6714f62faf5c",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "django/forms/__init__.py": {
        "distribution": "Django",
        "sha256": "4ba72438c9af517faf5524fa002f8cf01cec7d5430b8450074759a6cc37e3862",
        "role": "APP_IMPORT",
    },
    "crispy_forms/__init__.py": {
        "distribution": "django-crispy-forms",
        "sha256": "ab2455d40cf89b9ca103f371d6bfe8666230640649a4b4c9743c3da0325aaabf",
        "role": "APP_IMPORT",
    },
    "allauth/__init__.py": {
        "distribution": "django-allauth",
        "sha256": "a9683167501525db3522b36ad0688fb1450a5d6ca9ba056e79613da5b70ae346",
        "role": "APP_IMPORT",
    },
    "allauth/account/__init__.py": {
        "distribution": "django-allauth",
        "sha256": "f728e22ce7a6706161262a49eeb9e93eb6e621c7d35c12d47383c90625ecc3de",
        "role": "APP_IMPORT",
    },
    "allauth/account/apps.py": {
        "distribution": "django-allauth",
        "sha256": "39456344ecd8d607894b9c5f8db56994be331016a2d30a9ba7bc45ed97f92a3e",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "allauth/account/admin.py": {
        "distribution": "django-allauth",
        "sha256": "d5e416b6cb72f61ac2983158c2d5ee2a88f25550ce42e75332b8fe70c00fe8b3",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "allauth/socialaccount/__init__.py": {
        "distribution": "django-allauth",
        "sha256": "5fd3e0fbb4d0e99f8a0d20edf2f4e1e39f71253201b83a768a6192efb4fd6b54",
        "role": "APP_IMPORT",
    },
    "allauth/socialaccount/apps.py": {
        "distribution": "django-allauth",
        "sha256": "67d2743a6aa06acb1040d01d6682b28a5b87efe3ae5e9ba0820e57608653d118",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "allauth/socialaccount/admin.py": {
        "distribution": "django-allauth",
        "sha256": "198013a3905319b390307c0e08829abb654673cc44f057a0bbe99e21f74e2b0d",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "rest_framework/__init__.py": {
        "distribution": "djangorestframework",
        "sha256": "9cbb44aa2c3322b32f5ede8c73bb1b90a0fc0affbee590e0c4927bda9a9244ab",
        "role": "APP_IMPORT",
    },
    "rest_framework/apps.py": {
        "distribution": "djangorestframework",
        "sha256": "7beb280e7afa5b33b9614e152a58860603ffbe77aaa11f394a27ed43b1fb19ee",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "rest_framework/authtoken/__init__.py": {
        "distribution": "djangorestframework",
        "sha256": "365d9fb1063a703df7db57579837b461185085e7f40b86cfa2d866b322db6af8",
        "role": "APP_IMPORT",
    },
    "rest_framework/authtoken/apps.py": {
        "distribution": "djangorestframework",
        "sha256": "3b947fe3cc3c8347138552749364c7df1e6dec3d4a4dd377cec2b03d76436124",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "rest_framework/authtoken/admin.py": {
        "distribution": "djangorestframework",
        "sha256": "6a3ccf6378c4026d96c47568eca66997ca47e83ccf02e12155f165bda5e9573a",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "simple_history/__init__.py": {
        "distribution": "django-simple-history",
        "sha256": "737e410b8d3aab0ed7dd255a1cd17c35477864ff97d210fb5fd379bc0c825ec9",
        "role": "APP_IMPORT",
    },
    "simple_history/admin.py": {
        "distribution": "django-simple-history",
        "sha256": "2c71861254922abbb73c162a97bf1aa63c0474ab602a2235bb2c5dbb6f31bd4c",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "adminsortable/__init__.py": {
        "distribution": "django-admin-sortable",
        "sha256": "614ee6b713831aa4e9d9dcc8eef0139d9d2c4d12a006e95c863a1f712e1b3af9",
        "role": "APP_IMPORT",
    },
    "adminsortable/admin.py": {
        "distribution": "django-admin-sortable",
        "sha256": "977f7678f8521eb3d3ce4aea77354a765d7a6f8d813134edd707abf10695b7a4",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/users/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/users/apps.py": {
        "distribution": "native",
        "sha256": "2c55290e500536f3efe5e274bc20662f1849ba31075024c60fc80b586cc7351d",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/users/admin.py": {
        "distribution": "native",
        "sha256": "a315b0acd2f43ef041e1df38a49b2256943b3b123b73afee84dbd1f8ca8c9233",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/core/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/core/apps.py": {
        "distribution": "native",
        "sha256": "f6841f2685fad2cf22329d08070db43a8c8828135a291b60bb0ab118ec95333a",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/core/admin.py": {
        "distribution": "native",
        "sha256": "175b859234f3637765f0080451f914b571455b1e1076f6c1c251492ea5330b59",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/followup/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/followup/apps.py": {
        "distribution": "native",
        "sha256": "477fb958b3fabfeeb67b1e7939dcc0c818cd1912a9c2cc6755095ea1cbe9566c",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/followup/admin.py": {
        "distribution": "native",
        "sha256": "7985bd06c3e2d0403046aba96908ba816fc76a5fd26d73c59746be29375b49d1",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/workup/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/workup/apps.py": {
        "distribution": "native",
        "sha256": "5816c7027e25d48d5a82c86c6807366f7af568dd2f69f57cc0911c31f729871c",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/workup/admin.py": {
        "distribution": "native",
        "sha256": "5c659875738284b7acc262c2d20c5c97b763ad79a4f85f445872dbb01c82448b",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/demographics/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/demographics/apps.py": {
        "distribution": "native",
        "sha256": "66d013287111656fa8d65de3499633f70e3eb4ef9684a1a21cf736d6e254c313",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/demographics/admin.py": {
        "distribution": "native",
        "sha256": "86d2f8d79147b9f4f0257bb7ff905c616d4ba31665103b7ccfdc0ab534262d96",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/dashboard/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/dashboard/apps.py": {
        "distribution": "native",
        "sha256": "fd08561f2219f6c2e5c211b8c674b54f13105a66ef39b4c1b63942f41d6ed3dd",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/appointment/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/appointment/apps.py": {
        "distribution": "native",
        "sha256": "0e221dd8a7a2d27fe2b1dd8aec7c67a45d3fb9ee662c1969af0785bd67fa4b78",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/appointment/admin.py": {
        "distribution": "native",
        "sha256": "03ab2740d323c436094a8208b2994b866712fca74921807f338b686743ce4a8a",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/referral/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/referral/apps.py": {
        "distribution": "native",
        "sha256": "6edf9c6b4d46afee748a8585dff83a26e0f8443c36d584ff4be49688693c5f9b",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/referral/admin.py": {
        "distribution": "native",
        "sha256": "07518433280a16a9aeacadfa6765e0354a3589abd1356a0e80d082433223e339",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/audit/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/audit/apps.py": {
        "distribution": "native",
        "sha256": "45101a6e5668da8db343ed2f0acdda2cd83ab88013283523863b7c0667ef6744",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/audit/admin.py": {
        "distribution": "native",
        "sha256": "bcfb3323c25d342310b101175ebeda2d5b06504eca86fcd57834954c96efb92a",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/vaccine/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/vaccine/apps.py": {
        "distribution": "native",
        "sha256": "1c32507282de7c811e3f48f65d8f6bf17bc777481fd779c0b31702c5cddb5e1e",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/vaccine/admin.py": {
        "distribution": "native",
        "sha256": "b39ea3f0dac075d4aae32b62d676b0a0d97a74c5b3947e776490d39bb381268c",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/labs/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/labs/apps.py": {
        "distribution": "native",
        "sha256": "ddaef7f2f26d4a89147260e0b141c3f7156b0676ff8e5ddbeaabfb57ad91f5ed",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/labs/admin.py": {
        "distribution": "native",
        "sha256": "2c78d7a9ce125d30cc7d2f4751fd958a5b1704f2c3c2a385204d11d65f5b5529",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/inventory/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/inventory/apps.py": {
        "distribution": "native",
        "sha256": "c432125b6df11292cb8fc821288df2b5a80b553463e58092dbdd44310d2451fa",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/inventory/admin.py": {
        "distribution": "native",
        "sha256": "f54700ce059c67acd4de14295da7add12f81ca4e20f36e618ce9d42b5de39f7b",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/surveys/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/surveys/apps.py": {
        "distribution": "native",
        "sha256": "d347bf91e1068785074f99e75e919eca31b53cfe53d27859f02c4ec1144a9d25",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "osler/surveys/admin.py": {
        "distribution": "native",
        "sha256": "2646b737a277bb58d9384abc691b47c7d6f553a10f7f8c9597b1e0181fcfa8d2",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "osler/datadashboard/__init__.py": {
        "distribution": "native",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "role": "APP_IMPORT",
    },
    "osler/datadashboard/apps.py": {
        "distribution": "native",
        "sha256": "97591610219bd3ecd823df831e929c2559cd301fe280211a405aea8093414357",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "anymail/__init__.py": {
        "distribution": "django-anymail",
        "sha256": "0190528fd3b1766f8ce532748490af847c41dc00a63bdf4c539a5c69e057abfd",
        "role": "APP_IMPORT",
    },
    "anymail/apps.py": {
        "distribution": "django-anymail",
        "sha256": "b937f99036038df6bd0bd53a7f74d8c0bb36b69a4bfe915f39d0389cb7cde17c",
        "role": "APP_CONFIGURATION_AND_READY",
    },
    "config/wsgi.py": {
        "distribution": "native",
        "sha256": "f051db67f64dd298fa42f572cb5871657e63a5bf303401f86edf7be3225ecfce",
        "role": "SOURCE_DEFAULT_SETTINGS_ENTRY",
    },
    "config/settings/base.py": {
        "distribution": "native",
        "sha256": "61315622d94242fa55b85b4c2cbbe43ea2563db7a6063a75c541df9ce4e14325",
        "role": "SELECTED_SETTINGS_BASE",
    },
    "config/settings/production.py": {
        "distribution": "native",
        "sha256": "5e964383a83cf67d1e48fa0231168f0e2f29aa9d164307fbb4c862ab31dc3d54",
        "role": "SELECTED_SETTINGS_EXTENSION",
    },
    "osler/utils/admin.py": {
        "distribution": "native",
        "sha256": "a69fb6b59f801ff16ba76d5a0222594260a82aab56e9ddf8345981a9a14f4fef",
        "role": "ADMIN_REGISTRATION_HELPER_NO_SCHEMA_MUTATION",
    },
    "osler/users/forms.py": {
        "distribution": "native",
        "sha256": "63399940724d4468b85a2999f63b821ec67fbb50080606012fd69c37188d025a",
        "role": "FORMS_NOT_ORM_MODEL_CONSTRUCTION",
    },
    "django/apps/registry.py": {
        "distribution": "Django",
        "sha256": "2d8d7fc188872a319908a3e6001eb5d9f5237baf66b6b92d879be106f13952b3",
        "role": "APP_POPULATION_PHASES",
    },
    "django/apps/config.py": {
        "distribution": "Django",
        "sha256": "8c295a908b2ab6456a08405d24b524be2886f541d43d2a9f8f129f73fd300972",
        "role": "APP_SELECTION_AND_MODEL_IMPORT",
    },
    "django/contrib/admin/sites.py": {
        "distribution": "Django",
        "sha256": "5de0f18ed08914b654fc2adc5abf6678eb5dd046d11169605c0171323548fc7f",
        "role": "ADMIN_REGISTRY_NOT_MODEL_REGISTRY",
    },
    "django/utils/module_loading.py": {
        "distribution": "Django",
        "sha256": "d1a1fc03971e49ef74a583299b4e099225124a2be456a0adc9076e0e62a52093",
        "role": "ADMIN_AUTODISCOVERY",
    },
    "django/db/models/manager.py": {
        "distribution": "Django",
        "sha256": "209f3ccb0c823db7a93266512dd9c8674e44f1aa26c7b4660365c8bca3e2ed80",
        "role": "MANAGER_ANCESTRY_NOT_MODEL",
    },
    "allauth/account/managers.py": {
        "distribution": "django-allauth",
        "sha256": "43663e145f2aed578f75fe52e442563e64a0e575a4da54eca9d6d1cb36faafbd",
        "role": "MANAGERS_NOT_MODEL_FIELDS",
    },
    "django/contrib/auth/validators.py": {
        "distribution": "Django",
        "sha256": "e12535245e437380375936dd738e4fc46bac3bcafaae0ced806e6811bfc984ac",
        "role": "VALIDATOR_NOT_MODEL_FIELD",
    },
    "simple_history/models.py": {
        "distribution": "django-simple-history",
        "sha256": "0d19328d41b112efcb62c8f2554edf4025dc74a1708e054d6ec68d4e84c18342",
        "role": "HISTORY_CLASS_PREPARED_FACTORY",
    },
    "allauth/socialaccount/fields.py": {
        "distribution": "django-allauth",
        "sha256": "9cbffaa48b4386ff815e9b9eff8a97b85764bafcec8f13011dde7846c8bb602d",
        "role": "TEXT_FIELD_DELEGATION",
    },
    "adminsortable/models.py": {
        "distribution": "django-admin-sortable",
        "sha256": "94798f82f38830e29928768b38bf67abd5d2f3d026a227f688a1f91b544deebb",
        "role": "ABSTRACT_SORTABLE_BASE",
    },
}
