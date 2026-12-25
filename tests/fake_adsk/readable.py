"""A small design as the details page reads it. Like Fusion, it hands out a new Python object at
each read, any property can be made to raise (fail), and _read holds the names of those read."""


class Collection:
    def __init__(self, *values, **more):
        self._values = values
        self.count = len(values)
        self.__dict__.update(more)

    def item(self, index):
        return fresh(self._values[index])


class Facts:
    fail = None

    def __init__(self, **values):
        self.__dict__.update(values)

    def __getattribute__(self, name):
        if name.startswith('_') or name == 'fail':
            return object.__getattribute__(self, name)
        self.__dict__.setdefault('_read', set()).add(name)
        if name == self.fail:
            raise RuntimeError('error text with a private name')
        return fresh(object.__getattribute__(self, name))


def fresh(value):
    """Another Python object for the same thing, sharing its state."""
    if not isinstance(value, Facts):
        return value
    copy = Facts()
    copy.__dict__ = value.__dict__
    return copy


def body(name, side=1.0):
    return Facts(name=name, physicalProperties=Facts(mass=1.5, volume=side ** 3),
                 boundingBox=Facts(minPoint=Facts(x=0.0, y=0.0, z=0.0), maxPoint=Facts(x=side, y=side * 2, z=side * 3)))


def component(identity, name, *children, bodies=(), joints=()):
    """children: (component, times used, inserted from another design)."""
    used = [Facts(component=child, isReferencedComponent=linked) for child, times, linked in children for _ in range(times)]
    return Facts(id=identity, name=name, partNumber='PN-' + identity, description='', material=Facts(name='Steel'),
                 bRepBodies=Collection(*bodies), occurrences=Collection(*used), joints=Collection(*joints))


def parameter(name, feature=None):
    return Facts(name=name, expression='5 mm', value=0.5, unit='mm', comment='', createdBy=feature and Facts(name=feature))


def design():
    """An assembly: 2 brackets with 4 bolts each, and 3 more bolts of its own."""
    bolt = component('c3', '<bolt>\n日本語', bodies=[body('Bolt body')])
    bracket = component('c2', 'Bracket', (bolt, 4, False), bodies=[body('Plate', 2.0)])
    joint = Facts(name='Rigid 1', jointMotion=Facts(jointType=0), occurrenceOne=Facts(component=bracket),
                  occurrenceTwo=Facts(component=bolt))
    root = component('c1', 'Root', (bracket, 2, True), (bolt, 3, False), joints=[joint])
    features = [Facts(name='Sketch1', isGroup=False, entity=Facts(objectType='adsk::fusion::Sketch'), isSuppressed=False, healthState=0),
                Facts(name='Extrude1', isGroup=False, entity=Facts(objectType='adsk::fusion::ExtrudeFeature'), isSuppressed=True, healthState=1)]
    return Facts(isModified=False, designType=1,
                 unitsManager=Facts(defaultLengthUnits='mm', formatInternalValue=lambda value, unit, show: '%g mm' % (value * 10)),
                 userParameters=Collection(parameter('width')),
                 allParameters=Collection(parameter('width'), parameter('d1', 'Extrude1')),
                 timeline=Collection(*features, timelineGroups=Collection(Facts(name='Base', startIndex=1, endIndex=1))),
                 rootComponent=root, configurationTopTable=Facts(rows=Collection(Facts(name='Long'))))
